"""卡 3：PDF 逐页解析、扫描页 OCR、失败落库。"""

import json
import sqlite3
from pathlib import Path

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.errors import ApiError
from app.main import create_app
from app.ocr import BaiduOCRProvider
from app.pdf import PageText, needs_ocr

USER_A = {"X-User-Id": "user-a"}


class FakeProvider:
    name = "fake"

    def __init__(self, texts: dict[int, str] | None = None, error: Exception | None = None):
        self.texts = texts or {}
        self.error = error
        self.calls: list[list[int]] = []

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]:
        self.calls.append(list(page_numbers))
        if self.error is not None:
            raise self.error
        return {n: self.texts.get(n, f"OCR 第 {n} 页文本") for n in page_numbers}


def text_pdf(pages: int = 2) -> bytes:
    doc = pymupdf.open()
    for index in range(pages):
        page = doc.new_page()
        # 文本需超过 OCR 阈值（默认 30 字符），否则会被判为扫描页
        page.insert_text(
            (72, 72), f"credit report page {index + 1} 二代征信报告示例文本"
        )
    data = doc.tobytes()
    doc.close()
    return data


def blank_pdf(pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def build_client(tmp_path, provider=None, **overrides) -> TestClient:
    settings = Settings(_env_file=None, data_dir=tmp_path, **overrides)
    return TestClient(create_app(settings, ocr_provider=provider))


def upload(client: TestClient, data: bytes, name: str = "report.pdf"):
    return client.post(
        "/v1/jobs",
        files={"file": (name, data, "application/pdf")},
        headers=USER_A,
    )


def fetch_pages(tmp_path, job_id: str):
    conn = sqlite3.connect(tmp_path / "recognition.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT page, text, source, bbox FROM pages WHERE job_id = ? ORDER BY page",
            (job_id,),
        ).fetchall()
    finally:
        conn.close()


def test_electronic_pages_stored_with_text_and_bbox(tmp_path):
    with build_client(tmp_path) as client:
        job_id = upload(client, text_pdf(2)).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER_A).json()
    assert detail["status"] == "succeeded"
    assert detail["progress"] == 100

    rows = fetch_pages(tmp_path, job_id)
    assert len(rows) == 2
    assert [row["page"] for row in rows] == [1, 2]
    assert all(row["source"] == "text" for row in rows)
    assert "credit report page 1" in rows[0]["text"]
    assert json.loads(rows[0]["bbox"])  # 坐标非空且可解析


def test_scanned_page_goes_to_ocr(tmp_path):
    provider = FakeProvider(texts={1: "报告编号 20250101XXXX"})
    with build_client(tmp_path, provider=provider) as client:
        job_id = upload(client, blank_pdf(1)).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER_A).json()

    assert detail["status"] == "succeeded"
    assert provider.calls == [[1]]
    rows = fetch_pages(tmp_path, job_id)
    assert len(rows) == 1
    assert rows[0]["source"] == "ocr"
    assert rows[0]["text"] == "报告编号 20250101XXXX"


def test_ocr_failure_marks_job_failed(tmp_path):
    provider = FakeProvider(error=ApiError("OCR_FAILED", "百度 OCR 鉴权失败"))
    with build_client(tmp_path, provider=provider) as client:
        job_id = upload(client, blank_pdf(1)).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER_A).json()

    assert detail["status"] == "failed"
    assert detail["error_code"] == "OCR_FAILED"
    assert fetch_pages(tmp_path, job_id) == []


def test_missing_baidu_key_marks_ocr_failed(tmp_path):
    # 默认 baidu 且未配置密钥：扫描页必须失败，不能返回空文本冒充成功
    with build_client(tmp_path) as client:
        job_id = upload(client, blank_pdf(1)).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER_A).json()

    assert detail["status"] == "failed"
    assert detail["error_code"] == "OCR_FAILED"
    assert "密钥" in detail["error_message"]
    assert fetch_pages(tmp_path, job_id) == []


def test_needs_ocr_uses_threshold():
    assert needs_ocr(PageText(page=1, text="扫描页", bbox=None), 30) is True
    assert needs_ocr(PageText(page=1, text="一" * 30, bbox=None), 30) is False


def test_baidu_provider_parses_words_result(tmp_path):
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/2.0/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        captured.append(request)
        return httpx.Response(
            200, json={"words_result": [{"words": "报告编号"}, {"words": "123"}]}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BaiduOCRProvider("key", "secret", client=client)
    pdf_path = tmp_path / "blank.pdf"
    pdf_path.write_bytes(blank_pdf(1))

    assert provider.ocr_pages(pdf_path, [1]) == {1: "报告编号\n123"}
    assert captured[0].url.params["access_token"] == "tok"


def test_baidu_provider_requires_keys(tmp_path):
    pdf_path = tmp_path / "blank.pdf"
    pdf_path.write_bytes(blank_pdf(1))
    with pytest.raises(ApiError) as exc:
        BaiduOCRProvider(None, None).ocr_pages(pdf_path, [1])
    assert exc.value.code == "OCR_FAILED"


def test_baidu_provider_error_response_becomes_ocr_failed(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/2.0/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(200, json={"error_code": 17, "error_msg": "limit"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BaiduOCRProvider("key", "secret", client=client)
    pdf_path = tmp_path / "blank.pdf"
    pdf_path.write_bytes(blank_pdf(1))

    with pytest.raises(ApiError) as exc:
        provider.ocr_pages(pdf_path, [1])
    assert exc.value.code == "OCR_FAILED"


def test_baidu_provider_bad_credentials(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "invalid_client"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BaiduOCRProvider("bad", "bad", client=client)
    pdf_path = tmp_path / "blank.pdf"
    pdf_path.write_bytes(blank_pdf(1))

    with pytest.raises(ApiError) as exc:
        provider.ocr_pages(pdf_path, [1])
    assert exc.value.code == "OCR_FAILED"
