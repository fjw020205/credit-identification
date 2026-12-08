"""B 包：SLA 超时、token 预算、加密 PDF。"""

import copy
import json

import pymupdf
from fastapi.testclient import TestClient

from app import pipeline
from app.config import Settings
from app.main import create_app

USER = {"X-User-Id": "user-limits"}
VALID_ID = "11010519491231002X"


class FakeLLM:
    def __init__(self, response: dict, usage: dict | None = None):
        self.response = response
        self.last_usage = usage or {
            "model": "deepseek-flash",
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "latency_ms": 1,
        }

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
        return copy.deepcopy(self.response)


def valid_response() -> dict:
    return {
        "report_meta": {
            "report_id": "20250101XXXX",
            "query_time": "2025-01-01",
            "subject_name": "张三",
            "id_type": "身份证",
            "id_number": VALID_ID,
            "schema_version": "2.0",
        },
        "personal_info": {"name": "张三", "id_number": VALID_ID},
        "credit_summary": {"loan_count": 2, "overdue_count": 1, "total_debt_amount": 5000.0},
        "credit_details": [],
        "public_records": [],
        "query_records": [],
        "declarations": [],
        "field_evidence": {
            "name": {"value": "张三", "page": 1, "confidence": 0.9},
            "id_type": {"value": "身份证", "page": 1, "confidence": 0.9},
            "id_number": {"value": VALID_ID, "page": 1, "confidence": 0.9},
            "report_id": {"value": "20250101XXXX", "page": 1, "confidence": 0.9},
            "report_time": {"value": "2025-01-01", "page": 1, "confidence": 0.9},
            "credit_account_count": {"value": 2, "page": 1, "confidence": 0.9},
            "overdue_account_count": {"value": 1, "page": 1, "confidence": 0.9},
            "overdue_amount": {"value": 5000.0, "page": 1, "confidence": 0.9},
            "query_record_count": {"value": 2, "page": 3, "confidence": 0.9},
            "guarantee_count": {"value": 1, "page": 2, "confidence": 0.9},
        },
    }


def sample_pdf() -> bytes:
    doc = pymupdf.open()
    texts = [
        "二代征信报告\n报告编号：20250101XXXX\n信息概要\n信贷账户数：2\n"
        "逾期账户数：1\n逾期金额：5000.00\n查询记录条数：2\n担保笔数：1",
        "信贷交易信息明细\n某银行 贷款 余额 1000.00\n本页为合成测试样本，仅用于验证超时与预算",
        "查询记录\n2025-01-01 某银行 贷款审批\n本页为合成测试样本，仅用于验证超时与预算",
    ]
    for text in texts:
        doc.new_page().insert_text((60, 60), text, fontname="china-s")
    data = doc.tobytes()
    doc.close()
    return data


def encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((60, 60), "二代征信报告\n报告编号：X", fontname="china-s")
    data = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user"
    )
    doc.close()
    return data


def build_client(tmp_path, llm, **overrides):
    settings = Settings(_env_file=None, data_dir=tmp_path, **overrides)
    return TestClient(create_app(settings, llm_client=llm))


def upload(client: TestClient, data: bytes):
    return client.post(
        "/v1/jobs", files={"file": ("report.pdf", data, "application/pdf")}, headers=USER
    )


def test_encrypted_pdf_rejected(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response())) as client:
        resp = upload(client, encrypted_pdf())
    assert resp.status_code == 400
    assert resp.json()["error_code"] == "FILE_CORRUPT"
    assert "加密" in resp.json()["message"]


def test_sla_timeout_fails_job(tmp_path, monkeypatch):
    # 起点返回 0，之后都返回 10000 秒，必然超过 SLA
    calls = {"n": 0}

    def fake_now() -> float:
        calls["n"] += 1
        return 0.0 if calls["n"] == 1 else 10_000.0

    monkeypatch.setattr(pipeline, "_now", fake_now)

    with build_client(tmp_path, FakeLLM(valid_response())) as client:
        job_id = upload(client, sample_pdf()).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER).json()

    assert detail["status"] == "failed"
    assert detail["error_code"] == "TASK_TIMEOUT"


def test_token_budget_warning_keeps_result(tmp_path):
    llm = FakeLLM(
        valid_response(),
        usage={
            "model": "deepseek-flash",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "latency_ms": 1,
        },
    )
    with build_client(tmp_path, llm, llm_token_budget=100) as client:
        job_id = upload(client, sample_pdf()).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER).json()
        report = client.get(f"/v1/reports/{job_id}", headers=USER)

    assert detail["status"] == "succeeded"
    assert report.status_code == 200
    warnings = json.dumps(report.json()["warnings"], ensure_ascii=False)
    assert "超出预算" in warnings
