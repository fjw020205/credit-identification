"""第 4 轮：删除、失败重试、风险解读与 PDF 导出。"""

import json
import sqlite3

import pymupdf
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import connect, init_db
from app.jobs import insert_job, new_job_id, now_iso, transition
from app.main import create_app
from app.risk import CORE_FIELDS, build_risk

USER_A = {"X-User-Id": "user-a"}
USER_B = {"X-User-Id": "user-b"}

DEFAULT_FIELDS = {
    "name": {"value": "信小达", "page": 1, "status": "ok"},
    "id_type": {"value": "身份证", "page": 1, "status": "ok"},
    "id_number": {"value": "622926198108151111", "page": 1, "status": "uncertain"},
    "report_id": {"value": "2025052510051518624525", "page": 1, "status": "ok"},
    "report_time": {"value": "2025-05-25", "page": 1, "status": "ok"},
    "credit_account_count": {"value": "5", "page": 2, "status": "ok"},
    "overdue_account_count": {"value": "2", "page": 2, "status": "ok"},
    "overdue_amount": {"value": "1000.00", "page": 2, "status": "ok"},
    "query_record_count": {"value": "8", "page": 3, "status": "ok"},
    "guarantee_count": {"value": "1", "page": 3, "status": "ok"},
}


def pdf_bytes(text: str = "credit report") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        f"{text} 二代征信报告示例文本 姓名 张三 证件号码 110101199001011234 "
        "报告编号 2025010100000000000001 信贷账户 1 逾期账户 0",
    )
    data = doc.tobytes()
    doc.close()
    return data


def build_client(tmp_path) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, data_dir=tmp_path)))


def seed_succeeded_job(tmp_path, fields: dict | None = None):
    """直接落一条成功任务及其结果，避免测试依赖模型。"""
    init_db(tmp_path / "recognition.db")
    job_id = new_job_id()
    upload_dir = tmp_path / "uploads"
    index_dir = tmp_path / "index"
    upload_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = upload_dir / f"{job_id}.pdf"
    pdf_path.write_bytes(pdf_bytes())
    index_path = index_dir / f"{job_id}.faiss"
    index_path.write_bytes(b"fake-index")

    conn = connect(tmp_path / "recognition.db")
    try:
        insert_job(
            conn,
            job_id=job_id,
            user_id="user-a",
            file_hash=f"hash-{job_id}",
            original_name="report.pdf",
            page_count=1,
            stored_path=str(pdf_path),
        )
        transition(conn, job_id, "processing")
        transition(conn, job_id, "succeeded", progress=100)
        summary = json.dumps(
            {"report": {}, "sections": [], "warnings": [], "mode": "rag"},
            ensure_ascii=False,
        )
        conn.execute(
            "INSERT INTO reports (job_id, schema_version, summary, created_at) "
            "VALUES (?, '2.2', ?, ?)",
            (job_id, summary, now_iso()),
        )
        for key, item in (fields or DEFAULT_FIELDS).items():
            conn.execute(
                "INSERT INTO fields (job_id, field_key, value, raw, page, status, "
                "confidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    key,
                    str(item.get("value")),
                    json.dumps(item, ensure_ascii=False),
                    item.get("page"),
                    item.get("status", "ok"),
                    0.9,
                    now_iso(),
                ),
            )
        conn.execute(
            "INSERT INTO extract_samples (job_id, raw_snippet, clean_text, "
            "fields_json, created_at) VALUES (?, 'raw', 'clean', '{}', ?)",
            (job_id, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()
    return job_id, pdf_path, index_path


def test_delete_report_removes_data_files_and_keeps_audit(tmp_path):
    job_id, pdf_path, index_path = seed_succeeded_job(tmp_path)
    with build_client(tmp_path) as client:
        resp = client.delete(f"/v1/reports/{job_id}", headers=USER_A)
        assert resp.status_code == 204
        assert client.get(f"/v1/jobs/{job_id}", headers=USER_A).status_code == 404

    assert not pdf_path.exists()
    assert not index_path.exists()

    conn = sqlite3.connect(tmp_path / "recognition.db")
    try:
        assert conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None
        assert (
            conn.execute("SELECT 1 FROM reports WHERE job_id = ?", (job_id,)).fetchone()
            is None
        )
        assert (
            conn.execute(
                "SELECT 1 FROM extract_samples WHERE job_id = ?", (job_id,)
            ).fetchone()
            is None
        )
        actions = [
            row[0]
            for row in conn.execute(
                "SELECT action FROM audit WHERE job_id = ?", (job_id,)
            )
        ]
    finally:
        conn.close()
    assert "delete_report" in actions


def test_delete_rejects_other_user_and_active_job(tmp_path):
    job_id, _, _ = seed_succeeded_job(tmp_path)
    with build_client(tmp_path) as client:
        assert (
            client.delete(f"/v1/reports/{job_id}", headers=USER_B).status_code == 404
        )

    init_db(tmp_path / "recognition.db")
    active_id = new_job_id()
    conn = connect(tmp_path / "recognition.db")
    try:
        insert_job(
            conn,
            job_id=active_id,
            user_id="user-a",
            file_hash="active",
            original_name="active.pdf",
            page_count=1,
            stored_path=str(tmp_path / "uploads" / "active.pdf"),
        )
        conn.commit()
    finally:
        conn.close()
    with build_client(tmp_path) as client:
        resp = client.delete(f"/v1/reports/{active_id}", headers=USER_A)
    assert resp.status_code == 429
    assert resp.json()["error_code"] == "TASK_IN_PROGRESS"


def test_failed_same_file_is_retried(tmp_path):
    data = pdf_bytes()
    with build_client(tmp_path) as client:
        first = client.post(
            "/v1/jobs", files={"file": ("report.pdf", data, "application/pdf")}, headers=USER_A
        ).json()
        job_id = first["job_id"]

        conn = connect(tmp_path / "recognition.db")
        try:
            conn.execute(
                "UPDATE jobs SET status = 'failed', error_code = 'INVALID_INPUT' "
                "WHERE id = ?",
                (job_id,),
            )
            conn.execute(
                "INSERT INTO fields (job_id, field_key, status, created_at) "
                "VALUES (?, 'name', 'missing', ?)",
                (job_id, now_iso()),
            )
            conn.commit()
        finally:
            conn.close()

        second = client.post(
            "/v1/jobs", files={"file": ("report.pdf", data, "application/pdf")}, headers=USER_A
        ).json()
        assert second["job_id"] == job_id
        assert second.get("retried") is True

        detail = client.get(f"/v1/jobs/{job_id}", headers=USER_A).json()
        assert detail["status"] == "succeeded"

    conn = sqlite3.connect(tmp_path / "recognition.db")
    try:
        assert (
            conn.execute("SELECT COUNT(*) FROM fields WHERE job_id = ?", (job_id,)).fetchone()[0]
            == 0
        )
    finally:
        conn.close()


def test_report_includes_risk_and_export_pdf(tmp_path):
    job_id, _, _ = seed_succeeded_job(tmp_path)
    with build_client(tmp_path) as client:
        report = client.get(f"/v1/reports/{job_id}", headers=USER_A).json()
        risk = report["risk"]
        joined = " ".join(risk["points"])
        assert "2 个逾期账户" in joined
        assert "1,000.00" in joined
        assert "对外担保 1 笔" in joined
        assert "查询记录 8 条" in joined
        assert "证件号码" in joined
        assert "不构成信贷建议" in risk["disclaimer"]

        export = client.get(f"/v1/reports/{job_id}/export.pdf", headers=USER_A)
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("application/pdf")
        assert export.content[:5] == b"%PDF-"
        assert len(export.content) > 800

        assert (
            client.get(f"/v1/reports/{job_id}/export.pdf", headers=USER_B).status_code
            == 404
        )


def test_build_risk_without_abnormal_fields():
    fields = {key: {"value": "0", "status": "ok"} for key, _ in CORE_FIELDS}
    risk = build_risk(fields)
    assert len(risk["points"]) == 1
    assert "未发现明显" in risk["points"][0]
    assert risk["disclaimer"]
