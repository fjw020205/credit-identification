"""上传与任务 API：校验、幂等、并发限制、越权、状态机。"""

import sqlite3

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import connect, init_db
from app.jobs import insert_job, new_job_id, set_progress, transition
from app.main import create_app

USER_A = {"X-User-Id": "user-a"}
USER_B = {"X-User-Id": "user-b"}


def pdf_bytes(pages: int = 1, text: str = "credit report") -> bytes:
    doc = pymupdf.open()
    for index in range(pages):
        page = doc.new_page()
        # 文本需超过 OCR 阈值（默认 30 字符），否则会被判为扫描页
        page.insert_text((72, 72), f"{text} page {index + 1} 二代征信报告示例文本")
    data = doc.tobytes()
    doc.close()
    return data


def build_client(tmp_path, **overrides) -> TestClient:
    settings = Settings(_env_file=None, data_dir=tmp_path, **overrides)
    return TestClient(create_app(settings))


def upload(client: TestClient, data: bytes, name: str = "report.pdf", headers=None):
    return client.post(
        "/v1/jobs",
        files={"file": (name, data, "application/pdf")},
        headers=headers or USER_A,
    )


def seed_active_job(tmp_path, user_id: str = "user-a", status: str = "queued") -> str:
    """直接落一条 queued/processing 任务，用于验证并发限制与状态机。"""
    job_id = new_job_id()
    conn = connect(tmp_path / "recognition.db")
    try:
        insert_job(
            conn,
            job_id=job_id,
            user_id=user_id,
            file_hash=f"seed-{status}",
            original_name="seed.pdf",
            page_count=1,
            stored_path=str(tmp_path / "missing.pdf"),
        )
        if status != "queued":
            transition(conn, job_id, status)
        conn.commit()
    finally:
        conn.close()
    return job_id


def test_upload_returns_202_and_queued(tmp_path):
    with build_client(tmp_path) as client:
        resp = upload(client, pdf_bytes())
        assert resp.status_code == 202
        body = resp.json()
        assert body["job_id"].startswith("j_")
        assert body["status"] == "queued"

        # 后台任务在响应返回前已跑完：电子文本页不调用 OCR，直接成功
        detail = client.get(f"/v1/jobs/{body['job_id']}", headers=USER_A)
        assert detail.status_code == 200
        d = detail.json()
        assert d["status"] == "succeeded"
        assert d["progress"] == 100
        assert d["page_count"] == 1
        assert d["error_code"] is None


def test_set_progress_only_for_processing(tmp_path):
    init_db(tmp_path / "recognition.db")
    job_id = seed_active_job(tmp_path, status="processing")
    conn = connect(tmp_path / "recognition.db")
    try:
        set_progress(conn, job_id, 60)
        conn.commit()
        assert conn.execute("SELECT progress FROM jobs WHERE id = ?", (job_id,)).fetchone()[0] == 60
        # 已完成任务不再接受进度写入
        transition(conn, job_id, "succeeded", progress=100)
        set_progress(conn, job_id, 30)
        conn.commit()
        assert conn.execute("SELECT progress FROM jobs WHERE id = ?", (job_id,)).fetchone()[0] == 100
    finally:
        conn.close()


def test_same_file_returns_same_job(tmp_path):
    data = pdf_bytes()
    with build_client(tmp_path) as client:
        first = upload(client, data).json()
        second = upload(client, data).json()
    assert first["job_id"] == second["job_id"]

    conn = sqlite3.connect(tmp_path / "recognition.db")
    try:
        count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    finally:
        conn.close()
    assert count == 1


def test_second_different_file_rejected_while_active(tmp_path):
    with build_client(tmp_path) as client:
        seed_active_job(tmp_path)
        resp = upload(client, pdf_bytes(text="second"))
    assert resp.status_code == 429
    assert resp.json()["error_code"] == "TASK_IN_PROGRESS"


def test_non_pdf_rejected(tmp_path):
    with build_client(tmp_path) as client:
        resp = upload(client, b"hello", name="report.txt")
    assert resp.status_code == 400
    assert resp.json()["error_code"] == "FILE_TYPE_INVALID"


def test_empty_file_rejected(tmp_path):
    with build_client(tmp_path) as client:
        resp = upload(client, b"")
    assert resp.status_code == 400
    assert resp.json()["error_code"] == "FILE_TYPE_INVALID"


def test_corrupt_pdf_rejected(tmp_path):
    with build_client(tmp_path) as client:
        resp = upload(client, b"%PDF-1.7 broken content")
    assert resp.status_code == 400
    assert resp.json()["error_code"] == "FILE_CORRUPT"


def test_file_too_large_rejected(tmp_path):
    payload = b"%PDF-" + b"0" * (1024 * 1024 + 1024)
    with build_client(tmp_path, pdf_max_mb=1) as client:
        resp = upload(client, payload)
    assert resp.status_code == 413
    assert resp.json()["error_code"] == "FILE_TOO_LARGE"


def test_page_limit_rejected(tmp_path):
    with build_client(tmp_path, pdf_max_pages=2) as client:
        resp = upload(client, pdf_bytes(pages=3))
    assert resp.status_code == 413
    assert resp.json()["error_code"] == "PAGE_LIMIT_EXCEEDED"


def test_missing_user_is_unauthorized(tmp_path):
    with build_client(tmp_path) as client:
        resp = client.post(
            "/v1/jobs", files={"file": ("report.pdf", pdf_bytes(), "application/pdf")}
        )
    assert resp.status_code == 401
    assert resp.json()["error_code"] == "UNAUTHORIZED"


def test_api_key_checked_when_configured(tmp_path):
    with build_client(tmp_path, api_key="secret-key") as client:
        bad = upload(client, pdf_bytes())
        good = upload(client, pdf_bytes(), headers={**USER_A, "X-Api-Key": "secret-key"})
    assert bad.status_code == 401
    assert good.status_code == 202


def test_cross_user_gets_404(tmp_path):
    with build_client(tmp_path) as client:
        job_id = upload(client, pdf_bytes()).json()["job_id"]
        resp = client.get(f"/v1/jobs/{job_id}", headers=USER_B)
    assert resp.status_code == 404
    assert resp.json()["error_code"] == "NOT_FOUND"


def test_unknown_job_gets_404(tmp_path):
    with build_client(tmp_path) as client:
        resp = client.get("/v1/jobs/j_notexist", headers=USER_A)
    assert resp.status_code == 404


def test_state_machine_rejects_backwards(tmp_path):
    with build_client(tmp_path):
        job_id = seed_active_job(tmp_path)

    conn = sqlite3.connect(tmp_path / "recognition.db")
    conn.row_factory = sqlite3.Row
    try:
        transition(conn, job_id, "processing")
        transition(conn, job_id, "succeeded")
        with pytest.raises(ValueError):
            transition(conn, job_id, "processing")
    finally:
        conn.close()
