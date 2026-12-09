"""OCR 逐行文本与置信度：落库、查询、百度/本地 provider 覆盖。"""

import sqlite3
from pathlib import Path

import httpx
import pymupdf
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.ocr import (
    BaiduOCRProvider,
    OCRLine,
    OCRPageResult,
    _local_lines,
)

USER_A = {"X-User-Id": "user-a"}


def blank_pdf(pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


class FakeDetailedProvider:
    """模拟带逐行置信度的 OCR provider，不依赖真实授权。"""

    name = "fake-detailed"

    def __init__(self, lines: dict[int, list[OCRLine]]):
        self.lines = lines

    def ocr_pages(self, pdf_path: Path, page_numbers: list[int]) -> dict[int, str]:
        return {
            number: "\n".join(line.text for line in self.lines.get(number, []))
            for number in page_numbers
        }

    def ocr_pages_detailed(
        self, pdf_path: Path, page_numbers: list[int]
    ) -> dict[int, OCRPageResult]:
        return {
            number: OCRPageResult(
                text="\n".join(line.text for line in self.lines.get(number, [])),
                lines=self.lines.get(number, []),
            )
            for number in page_numbers
        }


def build_client(tmp_path, provider=None) -> TestClient:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    return TestClient(create_app(settings, ocr_provider=provider))


def test_baidu_detailed_keeps_text_and_confidence(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/2.0/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(
            200,
            json={
                "words_result": [
                    {
                        "words": "报告编号 123",
                        "probability": {"average": 0.97, "min": 0.95},
                        "location": {"left": 10, "top": 20, "width": 100, "height": 18},
                    },
                    {
                        "words": "姓名 张三",
                        "probability": {"average": 0.88},
                        "location": {"left": 10, "top": 45, "width": 90, "height": 18},
                    },
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BaiduOCRProvider("key", "secret", client=client)
    pdf_path = tmp_path / "blank.pdf"
    pdf_path.write_bytes(blank_pdf(1))

    # 旧接口行为不变
    assert provider.ocr_pages(pdf_path, [1]) == {1: "报告编号 123\n姓名 张三"}

    page = provider.ocr_pages_detailed(pdf_path, [1])[1]
    assert page.text == "报告编号 123\n姓名 张三"
    assert [line.text for line in page.lines] == ["报告编号 123", "姓名 张三"]
    assert page.lines[0].confidence == 0.97
    assert page.lines[0].left == 10.0
    assert page.lines[0].height == 18.0
    assert page.lines[1].line_no == 2


def test_local_lines_use_score_and_box():
    items = [
        [[[2, 3], [52, 3], [52, 23], [2, 23]], "报告编号 123", 0.91],
        [[[2, 30], [42, 30], [42, 50], [2, 50]], "姓名 张三", 0.85],
    ]
    lines = _local_lines(items, page=2)
    assert [line.text for line in lines] == ["报告编号 123", "姓名 张三"]
    assert lines[0].confidence == 0.91
    assert (lines[0].left, lines[0].top, lines[0].width, lines[0].height) == (
        2.0,
        3.0,
        50.0,
        20.0,
    )
    assert lines[1].page == 2


def test_pipeline_stores_lines_and_blocks_endpoint_returns_them(tmp_path):
    provider = FakeDetailedProvider(
        {
            1: [
                OCRLine(page=1, line_no=1, text="报告编号 123", confidence=0.96),
                OCRLine(
                    page=1,
                    line_no=2,
                    text="证件号 110101199001011234",
                    confidence=0.72,
                    left=8.0,
                    top=40.0,
                    width=120.0,
                    height=16.0,
                ),
            ]
        }
    )
    with build_client(tmp_path, provider=provider) as client:
        job_id = client.post(
            "/v1/jobs",
            files={"file": ("report.pdf", blank_pdf(1), "application/pdf")},
            headers=USER_A,
        ).json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER_A).json()
        blocks = client.get(f"/v1/reports/{job_id}/blocks", headers=USER_A).json()

    assert detail["status"] == "succeeded"

    conn = sqlite3.connect(tmp_path / "recognition.db")
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT page, line_no, text, confidence FROM ocr_lines "
            "WHERE job_id = ? ORDER BY page, line_no",
            (job_id,),
        ).fetchall()
    finally:
        conn.close()
    assert [row["line_no"] for row in rows] == [1, 2]
    assert rows[0]["confidence"] == 0.96
    assert rows[1]["text"] == "证件号 110101199001011234"

    assert blocks["count"] == 2
    assert blocks["ocr_line_count"] == 2
    first, second = blocks["ocr_lines"]
    assert first["text"] == "报告编号 123"
    assert first["confidence"] == 0.96
    # 对外返回的逐行文本同样打码
    assert "110101********1234" in second["text"]
    assert second["box"]["width"] == 120.0
