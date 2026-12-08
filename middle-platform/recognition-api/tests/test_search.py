"""卡 6：FAISS / BM25 检索与样本库。"""

import copy
import hashlib
import importlib.util
import json
import math
import sqlite3

import pymupdf
from fastapi.testclient import TestClient

from app.bm25 import tokenize
from app.config import Settings
from app.main import create_app
from app.samples import search_samples

USER = {"X-User-Id": "user-search"}
VALID_ID = "11010519491231002X"
FAISS_AVAILABLE = importlib.util.find_spec("faiss") is not None


class FakeEmbedder:
    model_name = "fake-embedder"
    dim = 16

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dim
            for token in tokenize(text):
                digest = hashlib.md5(token.encode("utf-8")).hexdigest()
                vector[int(digest, 16) % self.dim] += 1.0
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class FakeLLM:
    def __init__(self, response: dict):
        self.response = response
        self.last_usage = {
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
        "personal_info": {
            "name": "张三",
            "id_number": VALID_ID,
            "phone": "13800000000",
        },
        "credit_summary": {
            "loan_count": 2,
            "overdue_count": 1,
            "total_debt_amount": 5000.0,
        },
        "credit_details": [
            {"business_type": "贷款", "page": 2},
            {"business_type": "担保", "page": 2},
        ],
        "public_records": [],
        "query_records": [{"date": "2025-01-01", "page": 3}, {"date": "2025-01-02", "page": 3}],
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
    page1 = doc.new_page()
    page1.insert_text(
        (60, 60),
        "\n".join(
            [
                "二代征信报告",
                "报告编号：20250101XXXX",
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
        "信贷交易信息明细\n某银行 贷款 余额 1000.00\n"
        "某担保公司 担保 余额 0.00\n本页为合成测试样本，仅用于验证检索与样本库功能",
        fontname="china-s",
    )
    page3 = doc.new_page()
    page3.insert_text(
        (60, 60),
        "查询记录\n2025-01-01 某银行 贷款审批\n"
        "2025-01-02 某银行 贷后管理\n本页为合成测试样本，仅用于验证检索与样本库功能",
        fontname="china-s",
    )
    data = doc.tobytes()
    doc.close()
    return data


def blank_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def build_client(tmp_path, llm, embedder):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    return TestClient(create_app(settings, llm_client=llm, embedder=embedder))


def upload(client: TestClient, data: bytes):
    return client.post(
        "/v1/jobs",
        files={"file": ("report.pdf", data, "application/pdf")},
        headers=USER,
    )


def run_job(client: TestClient, data: bytes) -> str:
    job_id = upload(client, data).json()["job_id"]
    detail = client.get(f"/v1/jobs/{job_id}", headers=USER).json()
    assert detail["status"] in ("succeeded", "failed")
    return job_id


def search(client: TestClient, job_id: str, query: str):
    return client.post(
        "/v1/search",
        json={"job_id": job_id, "query": query, "top_k": 5},
        headers=USER,
    )


def test_search_returns_chunks_with_pages(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        job_id = run_job(client, sample_pdf())
        resp = search(client, job_id, "逾期")

    assert resp.status_code == 200
    body = resp.json()
    assert body["results"]
    assert body["message"] is None
    assert all(isinstance(item["page"], int) for item in body["results"])
    assert all(item["text"] for item in body["results"])
    assert body["vector_used"] is FAISS_AVAILABLE


def test_search_without_chunks_returns_not_found(tmp_path):
    # 空白扫描页无 OCR 密钥，任务失败且没有 chunks
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        job_id = run_job(client, blank_pdf())
        resp = search(client, job_id, "查询")

    assert resp.status_code == 200
    assert resp.json()["results"] == []
    assert resp.json()["message"] == "未找到"


def test_corrupt_index_falls_back_to_bm25(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        job_id = run_job(client, sample_pdf())
        index_path = tmp_path / "index" / f"{job_id}.faiss"
        if not index_path.exists():
            return  # 没装 faiss 时本身就走 BM25
        index_path.write_bytes(b"broken index")
        resp = search(client, job_id, "逾期")

    assert resp.status_code == 200
    assert resp.json()["results"]
    assert resp.json()["vector_used"] is False


def test_search_masks_id_number(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        job_id = run_job(client, sample_pdf())
        resp = search(client, job_id, "证件号码")
    body = json.dumps(resp.json(), ensure_ascii=False)
    assert VALID_ID not in body
    assert "********" in body


def test_search_other_user_404(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        job_id = run_job(client, sample_pdf())
        resp = client.post(
            "/v1/search",
            json={"job_id": job_id, "query": "逾期"},
            headers={"X-User-Id": "someone-else"},
        )
    assert resp.status_code == 404


def test_sample_saved_masked_and_searchable(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        job_id = run_job(client, sample_pdf())

    conn = sqlite3.connect(tmp_path / "recognition.db")
    conn.row_factory = sqlite3.Row
    try:
        samples = conn.execute("SELECT * FROM extract_samples").fetchall()
        assert len(samples) == 1
        sample = samples[0]
        assert VALID_ID not in sample["clean_text"]
        assert "13800000000" not in sample["clean_text"]
        assert sample["validated_by"] == "rule"
        fields = json.loads(sample["fields_json"])
        assert fields["name"]["value"] == "张*"
        assert VALID_ID not in sample["fields_json"]

        settings = Settings(_env_file=None, data_dir=tmp_path)
        results = search_samples(conn, "逾期", 3, settings, FakeEmbedder())
    finally:
        conn.close()

    assert results
    assert results[0]["sample_id"] == sample["id"]


def test_sample_search_endpoint_masks_values(tmp_path):
    with build_client(tmp_path, FakeLLM(valid_response()), FakeEmbedder()) as client:
        run_job(client, sample_pdf())
        resp = client.post(
            "/v1/search/samples",
            json={"query": "逾期", "top_k": 3},
            headers=USER,
        )
    assert resp.status_code == 200
    assert resp.json()["results"]
    body = json.dumps(resp.json(), ensure_ascii=False)
    assert VALID_ID not in body
    assert "张*" in body


def test_uncertain_sample_not_saved(tmp_path):
    response = valid_response()
    bad_id = "110105194912310021"
    response["report_meta"]["id_number"] = bad_id
    response["personal_info"]["id_number"] = bad_id
    response["field_evidence"]["id_number"]["value"] = bad_id

    with build_client(tmp_path, FakeLLM(response), FakeEmbedder()) as client:
        run_job(client, sample_pdf())

    conn = sqlite3.connect(tmp_path / "recognition.db")
    try:
        count = conn.execute("SELECT COUNT(*) FROM extract_samples").fetchone()[0]
    finally:
        conn.close()
    assert count == 0
