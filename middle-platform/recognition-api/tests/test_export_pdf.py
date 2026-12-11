"""导出 PDF：10 个明细板块、页码、脱敏，且不含原文与 OCR 逐行。"""

import json

import pymupdf
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import connect, init_db
from app.jobs import insert_job, new_job_id, now_iso, transition
from app.main import create_app
from app.reports import save_report

USER_A = {"X-User-Id": "user-a"}
USER_B = {"X-User-Id": "user-b"}

RAW_PAGE_TEXT = "原文整页文本：张三 账户明细 不应出现在导出文件"
RAW_OCR_LINE = "OCR 逐行：还款状态 NNN1 不应出现在导出文件"

FIELDS = {
    "name": {"value": "信小达", "page": 1, "status": "ok"},
    "id_type": {"value": "身份证", "page": 1, "status": "ok"},
    "id_number": {"value": "110101199001011234", "page": 1, "status": "ok"},
    "report_id": {"value": "2025052510051518624525", "page": 1, "status": "ok"},
    "report_time": {"value": "2025-05-25", "page": 1, "status": "ok"},
    "credit_account_count": {"value": "2", "page": 2, "status": "ok"},
    "overdue_account_count": {"value": "1", "page": 2, "status": "ok"},
    "overdue_amount": {"value": "1000.00", "page": 2, "status": "ok"},
    "query_record_count": {"value": "1", "page": 3, "status": "ok"},
    "guarantee_count": {"value": "1", "page": 3, "status": "uncertain"},
}

REPORT = {
    "report_meta": {"report_id": "2025052510051518624525", "page": 1},
    "personal_info": {
        "name": "信小达",
        "id_number": "110101199001011234",
        "phone": "13900001111",
        "page": 1,
    },
    "credit_summary": {"loan_count": 2, "overdue_count": 1, "page": 2},
    "credit_details": [
        {
            "account_id": "ACC-001",
            "organization": "某银行",
            "balance": "1000.00",
            "repayment_status_raw": "NNNNNNNNNNNNNNNNNNNNNNN1",
            "page": 4,
        }
    ],
    "recovery_records": [
        {"organization": "某资管", "claim_amount": "2000.00", "page": 9}
    ],
    "guarantee_records": [
        {"organization": "某担保", "responsibility_amount": "5000.00", "page": 10}
    ],
    "public_records": [{"content": "无行政处罚记录", "page": 12}],
    "query_records": [
        {"query_org": "某银行", "query_reason": "贷款审批", "page": 13}
    ],
    "declarations": [{"content": "本人声明内容摘要", "page": 15}],
    "glossary": [{"term": "逾期", "definition": "未按约定时间还款", "page": 16}],
}


def build_client(tmp_path) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, data_dir=tmp_path)))


def seed_job(tmp_path) -> str:
    init_db(tmp_path / "recognition.db")
    job_id = new_job_id()
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = upload_dir / f"{job_id}.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), RAW_PAGE_TEXT)
    pdf_path.write_bytes(doc.tobytes())
    doc.close()

    conn = connect(tmp_path / "recognition.db")
    try:
        insert_job(
            conn,
            job_id=job_id,
            user_id="user-a",
            file_hash=f"hash-{job_id}",
            original_name="report.pdf",
            page_count=16,
            stored_path=str(pdf_path),
        )
        transition(conn, job_id, "processing")
        transition(conn, job_id, "succeeded", progress=100)
        save_report(
            conn,
            job_id,
            schema_version="2.2",
            report=REPORT,
            sections=[],
            fields=FIELDS,
            warnings=["担保笔数需人工复核"],
            mode="rag",
        )
        conn.execute(
            "INSERT INTO pages (job_id, page, text, source, created_at) "
            "VALUES (?, 1, ?, 'text', ?)",
            (job_id, RAW_PAGE_TEXT, now_iso()),
        )
        conn.execute(
            "INSERT INTO ocr_lines (job_id, page, line_no, text, confidence, created_at) "
            "VALUES (?, 1, 1, ?, 0.95, ?)",
            (job_id, RAW_OCR_LINE, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()
    return job_id


def export_text(tmp_path, job_id: str) -> tuple[str, int]:
    with build_client(tmp_path) as client:
        resp = client.get(f"/v1/reports/{job_id}/export.pdf", headers=USER_A)
        assert resp.status_code == 200
        content = resp.content
    doc = pymupdf.open(stream=content, filetype="pdf")
    try:
        text = "\n".join(page.get_text() for page in doc)
        return text, doc.page_count
    finally:
        doc.close()


def test_export_contains_all_detail_sections(tmp_path):
    job_id = seed_job(tmp_path)
    text, _ = export_text(tmp_path, job_id)

    for title in (
        "报告信息",
        "个人信息",
        "信贷汇总",
        "信贷明细",
        "追偿记录",
        "担保记录",
        "公共记录",
        "查询记录",
        "声明与异议",
        "术语表",
    ):
        assert title in text, title

    assert "ACC-001" in text
    assert "某担保" in text
    assert "贷款审批" in text
    assert "未按约定时间还款" in text


def test_export_keeps_page_numbers_and_warnings(tmp_path):
    job_id = seed_job(tmp_path)
    text, _ = export_text(tmp_path, job_id)

    # 明细里的页码：账户在第 4 页、查询记录在第 13 页
    assert "第 4 页" in text
    assert "第 13 页" in text
    # 核心字段的页码同样保留
    assert "第 2 页" in text
    assert "担保笔数需人工复核" in text


def test_export_masks_sensitive_values(tmp_path):
    job_id = seed_job(tmp_path)
    text, _ = export_text(tmp_path, job_id)

    assert "110101199001011234" not in text
    assert "110101********1234" in text
    assert "13900001111" not in text
    assert "139****1111" in text


def test_export_excludes_raw_text_and_ocr_lines(tmp_path):
    job_id = seed_job(tmp_path)
    text, _ = export_text(tmp_path, job_id)

    assert "不应出现在导出文件" not in text
    assert "张三" not in text


def test_export_has_page_footer(tmp_path):
    job_id = seed_job(tmp_path)
    text, page_count = export_text(tmp_path, job_id)

    assert page_count >= 1
    assert f"第 1 / {page_count} 页" in text
    assert f"第 {page_count} / {page_count} 页" in text


def test_export_footer_has_serial_and_time(tmp_path):
    job_id = seed_job(tmp_path)
    text, _ = export_text(tmp_path, job_id)

    assert "导出流水 A" in text
    assert "导出时间" in text
    assert "本文件不含报告原文与 OCR 逐行文本" in text

    conn = connect(tmp_path / "recognition.db")
    try:
        row = conn.execute(
            "SELECT actor FROM audit WHERE job_id = ? AND action = 'export_pdf'",
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None and row["actor"] == "user-a"


def test_export_rejects_other_user(tmp_path):
    job_id = seed_job(tmp_path)
    with build_client(tmp_path) as client:
        assert (
            client.get(f"/v1/reports/{job_id}/export.pdf", headers=USER_B).status_code
            == 404
        )


def test_export_empty_report_still_renders(tmp_path):
    """没有明细（summary 为空）时导出不报错，只有核心字段与解读。"""
    job_id = seed_job(tmp_path)
    conn = connect(tmp_path / "recognition.db")
    try:
        empty = json.dumps(
            {"report": None, "sections": [], "warnings": [], "mode": "rag"},
            ensure_ascii=False,
        )
        conn.execute(
            "UPDATE reports SET summary = ? WHERE job_id = ?", (empty, job_id)
        )
        conn.commit()
    finally:
        conn.close()

    text, _ = export_text(tmp_path, job_id)
    assert "核心字段" in text
    assert "信贷明细" not in text
