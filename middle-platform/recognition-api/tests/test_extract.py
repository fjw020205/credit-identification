"""卡 4：章节切分、字段抽取、校验与结果查询。"""

import copy
import sqlite3

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import ApiError
from app.extract import _normalize_report
from app.llm import DeepSeekClient
from app.main import create_app
from app.pages import StoredPage
from app.sections import split_sections
from app.validate import (
    CORE_FIELDS,
    normalize_amount,
    normalize_date,
    validate_fields,
)

USER = {"X-User-Id": "user-extract"}
VALID_ID = "11010519491231002X"


class FakeLLM:
    def __init__(self, response: dict):
        self.response = response
        self.calls: list[tuple[str, str]] = []
        self.last_usage = {
            "model": "deepseek-flash",
            "prompt_tokens": 1200,
            "completion_tokens": 300,
            "latency_ms": 4500,
        }

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
        self.calls.append((system_prompt, user_prompt))
        return copy.deepcopy(self.response)


class ErrorLLM:
    def __init__(self, code: str):
        self.code = code
        self.calls = 0

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
        self.calls += 1
        raise ApiError(self.code, "模型不可用")


class WriteDuringLLM(FakeLLM):
    """模拟模型调用期间另一个请求写库，验证没有长事务占着写锁。"""

    def __init__(self, db_path):
        super().__init__(valid_response())
        self.db_path = db_path

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
        conn = sqlite3.connect(self.db_path, timeout=0.1)
        try:
            conn.execute(
                "INSERT INTO audit (actor, action, created_at) "
                "VALUES ('probe', 'probe', '2026-12-08T00:00:00+00:00')"
            )
            conn.commit()
        finally:
            conn.close()
        return super().complete_json(system_prompt, user_prompt)


def valid_response() -> dict:
    return {
        "report_meta": {
            "report_id": "20250101XXXX",
            "query_time": "2025-01-01",
            "subject_name": "张三",
            "id_type": "身份证",
            "id_number": VALID_ID,
            "query_org": "某银行",
            "query_reason": "贷款审批",
            "schema_version": "2.0",
            "overall_confidence": 0.95,
        },
        "personal_info": {
            "name": "张三",
            "id_number": VALID_ID,
            "gender": "男",
            "birth_date": "1949-12-31",
            "marital_status": "已婚",
            "education": "本科",
            "address": "某市某区",
            "phone": "13800000000",
            "confidence": 0.95,
        },
        "credit_summary": {
            "loan_count": 2,
            "credit_card_count": 0,
            "overdue_count": 1,
            "total_debt_amount": 5000.0,
            "confidence": 0.9,
        },
        "credit_details": [
            {"organization": "某银行", "business_type": "贷款", "page": 2},
            {"organization": "某银行", "business_type": "贷记卡", "page": 2},
        ],
        "recovery_records": [],
        "guarantee_records": [
            {"organization": "某担保公司", "page": 2},
        ],
        "public_records": [],
        "query_records": [
            {"date": "2025-01-01", "org": "某银行", "reason": "贷款审批", "page": 3},
            {"date": "2025-01-02", "org": "某银行", "reason": "贷后管理", "page": 3},
        ],
        "declarations": [],
        "field_evidence": {
            "name": {"value": "张三", "raw": "张三", "page": 1, "confidence": 0.99},
            "id_type": {"value": "身份证", "raw": "身份证", "page": 1, "confidence": 0.99},
            "id_number": {
                "value": VALID_ID,
                "raw": VALID_ID,
                "page": 1,
                "confidence": 0.99,
            },
            "report_id": {
                "value": "20250101XXXX",
                "raw": "20250101XXXX",
                "page": 1,
                "confidence": 0.99,
            },
            "report_time": {
                "value": "2025-01-01",
                "raw": "2025-01-01",
                "page": 1,
                "confidence": 0.99,
            },
            "credit_account_count": {"value": 2, "page": 1, "confidence": 0.9},
            "overdue_account_count": {"value": 1, "page": 1, "confidence": 0.9},
            "overdue_amount": {"value": 5000.0, "page": 1, "confidence": 0.9},
            "query_record_count": {"value": 2, "page": 3, "confidence": 0.9},
            "guarantee_count": {"value": 1, "page": 2, "confidence": 0.9},
        },
    }


def sample_pdf() -> bytes:
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text(
        (60, 60),
        "\n".join(
            [
                "二代征信报告",
                "报告编号：20250101XXXX",
                "报告时间：2025-01-01",
                "姓名：张三",
                "证件类型：身份证",
                f"证件号码：{VALID_ID}",
                "信息概要",
                "信贷账户数：2",
                "逾期账户数：1",
                "逾期金额：5000.00",
                "查询记录条数：2",
                "担保笔数：1",
            ]
        ),
        fontname="china-s",
    )
    page2 = doc.new_page()
    page2.insert_text(
        (60, 60),
        "\n".join(
            [
                "信贷交易信息明细",
                "某银行 贷款 余额 1000.00 状态 正常",
                "某担保公司 担保 余额 0.00 状态 正常",
            ]
        ),
        fontname="china-s",
    )
    page3 = doc.new_page()
    page3.insert_text(
        (60, 60),
        "\n".join(
            [
                "查询记录",
                "2025-01-01 某银行 贷款审批",
                "2025-01-02 某银行 贷后管理",
            ]
        ),
        fontname="china-s",
    )
    data = doc.tobytes()
    doc.close()
    return data


def plain_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 60), text, fontname="china-s")
    data = doc.tobytes()
    doc.close()
    return data


def build_client(tmp_path, llm=None, **overrides) -> TestClient:
    settings = Settings(_env_file=None, data_dir=tmp_path, **overrides)
    return TestClient(create_app(settings, llm_client=llm))


def upload(client: TestClient, data: bytes):
    return client.post(
        "/v1/jobs",
        files={"file": ("report.pdf", data, "application/pdf")},
        headers=USER,
    )


def run_job(client: TestClient, data: bytes):
    job_id = upload(client, data).json()["job_id"]
    return job_id, client.get(f"/v1/jobs/{job_id}", headers=USER).json()


def test_extract_all_core_fields_with_pages(tmp_path):
    llm = FakeLLM(valid_response())
    with build_client(tmp_path, llm) as client:
        job_id, detail = run_job(client, sample_pdf())
        assert detail["status"] == "succeeded"
        result = client.get(f"/v1/reports/{job_id}", headers=USER)

    assert result.status_code == 200
    body = result.json()
    assert set(body["fields"]) == set(CORE_FIELDS)
    for item in body["fields"].values():
        assert item["status"] == "ok"
        assert isinstance(item["page"], int) and item["page"] >= 1
    assert body["report"]["report_meta"]["report_id"] == "20250101XXXX"
    names = [section["name"] for section in body["sections"]]
    assert "报告头" in names and "信息概要" in names and "查询记录" in names
    assert body["mode"] == "llm"

    system_prompt, user_prompt = llm.calls[0]
    assert "字段词典" in system_prompt
    assert "【第 1 页 / 报告头】" in user_prompt


def test_bad_id_checksum_marked_uncertain(tmp_path):
    response = valid_response()
    bad_id = "110105194912310021"
    response["report_meta"]["id_number"] = bad_id
    response["personal_info"]["id_number"] = bad_id
    response["field_evidence"]["id_number"]["value"] = bad_id
    llm = FakeLLM(response)

    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())
        body = client.get(f"/v1/reports/{job_id}", headers=USER).json()
    assert body["fields"]["id_number"]["status"] == "uncertain"


def test_name_conflict_lists_all_values(tmp_path):
    response = valid_response()
    response["field_evidence"]["name"]["alternatives"] = ["张山"]
    llm = FakeLLM(response)

    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())
        body = client.get(f"/v1/reports/{job_id}", headers=USER).json()
    name = body["fields"]["name"]
    assert name["status"] == "uncertain"
    assert name["value"] is None
    assert "张三" in name["alternatives"] and "张山" in name["alternatives"]


def test_summary_detail_mismatch_marked_uncertain(tmp_path):
    response = valid_response()
    response["field_evidence"]["credit_account_count"]["value"] = 3
    llm = FakeLLM(response)

    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())
        body = client.get(f"/v1/reports/{job_id}", headers=USER).json()
    assert body["fields"]["credit_account_count"]["status"] == "uncertain"
    assert any("不一致" in warning for warning in body["warnings"])


def test_missing_field_marked_missing(tmp_path):
    response = valid_response()
    response["field_evidence"].pop("guarantee_count")
    llm = FakeLLM(response)

    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())
        body = client.get(f"/v1/reports/{job_id}", headers=USER).json()
    assert body["fields"]["guarantee_count"]["status"] == "missing"
    assert body["fields"]["guarantee_count"]["value"] is None


def test_non_credit_input_rejected_without_calling_llm(tmp_path):
    llm = FakeLLM(valid_response())
    with build_client(tmp_path, llm) as client:
        job_id, detail = run_job(
            client, plain_pdf("hello world, this is an ordinary weather document.")
        )
    assert detail["status"] == "failed"
    assert detail["error_code"] == "INVALID_INPUT"
    assert llm.calls == []


def test_model_invalid_input_rejected(tmp_path):
    llm = FakeLLM({"error": "invalid_input", "message": "无法识别为二代征信报告"})
    with build_client(tmp_path, llm) as client:
        job_id, detail = run_job(client, sample_pdf())
    assert detail["status"] == "failed"
    assert detail["error_code"] == "INVALID_INPUT"


def test_llm_timeout_retries_once(tmp_path):
    llm = ErrorLLM("LLM_TIMEOUT")
    with build_client(tmp_path, llm) as client:
        job_id, detail = run_job(client, sample_pdf())
    assert detail["status"] == "failed"
    assert detail["error_code"] == "LLM_TIMEOUT"
    assert llm.calls == 2


def test_llm_auth_failure_no_retry(tmp_path):
    llm = ErrorLLM("LLM_AUTH_FAILED")
    with build_client(tmp_path, llm) as client:
        job_id, detail = run_job(client, sample_pdf())
    assert detail["status"] == "failed"
    assert detail["error_code"] == "LLM_AUTH_FAILED"
    assert llm.calls == 1


def test_no_key_skips_extraction(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with build_client(tmp_path) as client:
        job_id, detail = run_job(client, sample_pdf())
        result = client.get(f"/v1/reports/{job_id}", headers=USER)
    assert detail["status"] == "succeeded"
    assert result.status_code == 404


def test_report_not_visible_to_other_user(tmp_path):
    llm = FakeLLM(valid_response())
    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())
        resp = client.get(
            f"/v1/reports/{job_id}", headers={"X-User-Id": "someone-else"}
        )
    assert resp.status_code == 404


def test_field_values_are_persisted(tmp_path):
    llm = FakeLLM(valid_response())
    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())

    conn = sqlite3.connect(tmp_path / "recognition.db")
    try:
        rows = dict(
            conn.execute(
                "SELECT field_key, status FROM fields WHERE job_id = ?", (job_id,)
            ).fetchall()
        )
        report = conn.execute(
            "SELECT schema_version FROM reports WHERE job_id = ?", (job_id,)
        ).fetchone()
    finally:
        conn.close()
    assert len(rows) == len(CORE_FIELDS)
    assert report[0] == "2.0"


def test_usage_recorded_and_returned(tmp_path):
    llm = FakeLLM(valid_response())
    with build_client(tmp_path, llm) as client:
        job_id, _ = run_job(client, sample_pdf())
        usage = client.get(f"/v1/reports/{job_id}", headers=USER).json()["usage"]

    assert usage["model"] == "deepseek-flash"
    assert usage["prompt_tokens"] == 1200
    assert usage["completion_tokens"] == 300
    assert usage["latency_ms"] == 4500


def test_amount_and_date_normalization():
    assert normalize_amount("1.5万元") == 15000.0
    assert normalize_amount("5,000.00") == 5000.0
    assert normalize_amount("-1") is None
    assert normalize_date("2025年1月1日") == "2025-01-01"
    assert normalize_date("2025.13.01") is None


def test_concurrent_write_not_blocked_during_llm(tmp_path):
    llm = WriteDuringLLM(tmp_path / "recognition.db")
    with build_client(tmp_path, llm) as client:
        job_id, detail = run_job(client, sample_pdf())
        assert detail["status"] == "succeeded"
        assert client.get(f"/v1/jobs/{job_id}", headers=USER).status_code == 200


def test_guarantee_count_checked_against_guarantee_records():
    response = valid_response()
    response["guarantee_records"] = [{"account": "账户1", "page": 2}]
    report = _normalize_report(response)
    fields, warnings = validate_fields(response["field_evidence"], 15, report)
    assert fields["guarantee_count"]["status"] == "ok"
    assert not any("担保笔数" in warning for warning in warnings)

    response["guarantee_records"] = []
    report = _normalize_report(response)
    fields, warnings = validate_fields(response["field_evidence"], 15, report)
    assert fields["guarantee_count"]["status"] == "uncertain"
    assert any("担保笔数" in warning for warning in warnings)


def test_summary_line_not_treated_as_section_heading():
    pages = [
        StoredPage(
            page=1,
            text="信息概要\n查询记录条数：2\n担保笔数：1",
            source="text",
            bbox=None,
        )
    ]
    blocks = split_sections(pages)
    assert [block.section for block in blocks] == ["信息概要"]
    assert "查询记录条数" in blocks[0].text


def _llm_returning(content: str) -> DeepSeekClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": content}, "finish_reason": "stop"}
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return DeepSeekClient("key", "https://example.com", "deepseek-flash", client=client)


def test_llm_json_tolerates_fences_and_prose():
    fenced = '```json\n{"a": 1}\n```'
    prose = '结果如下：{"a": 2}，请核对。'
    assert _llm_returning(fenced).complete_json("s", "u") == {"a": 1}
    assert _llm_returning(prose).complete_json("s", "u") == {"a": 2}


def test_llm_bad_json_raises():
    with pytest.raises(ApiError) as exc:
        _llm_returning("这不是 JSON").complete_json("s", "u")
    assert exc.value.code == "LLM_TIMEOUT"


def test_glossary_and_extended_account_fields_kept(tmp_path):
    response = valid_response()
    response["glossary"] = [{"term": "C", "definition": "结清", "page": 15}]
    response["credit_details"][0]["repayment_status_raw"] = "N" * 24
    response["credit_details"][0]["account_id"] = "ACC-001"

    with build_client(tmp_path, FakeLLM(response)) as client:
        job_id, _ = run_job(client, sample_pdf())
        body = client.get(f"/v1/reports/{job_id}", headers=USER).json()

    assert body["report"]["glossary"][0]["definition"] == "结清"
    account = body["report"]["credit_details"][0]
    assert account["repayment_status_raw"] == "N" * 24
    assert account["account_id"] == "ACC-001"


def test_blocks_endpoint_returns_lines_and_checks_owner(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response())) as client:
        job_id, _ = run_job(client, sample_pdf())
        resp = client.get(f"/v1/reports/{job_id}/blocks", headers=USER)
        other = client.get(
            f"/v1/reports/{job_id}/blocks", headers={"X-User-Id": "someone-else"}
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == len(body["blocks"])
    assert body["count"] > 0
    assert all(isinstance(item["words"], str) and item["page"] >= 1 for item in body["blocks"])
    assert other.status_code == 404
