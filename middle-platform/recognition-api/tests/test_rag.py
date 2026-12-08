"""向量库抽取链路：报告应由检索片段生成（mode=rag）。"""

import json
import sqlite3

import pymupdf
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from test_search import FakeEmbedder, FakeLLM, valid_response

USER = {"X-User-Id": "user-rag"}
VALID_ID = "11010519491231002X"


def long_pdf() -> bytes:
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text(
        (50, 50),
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
    detail_lines = ["信贷交易信息明细"]
    for index in range(1, 13):
        detail_lines.append(
            f"账户{index} 某银行 贷款 余额 {index * 1000}.00 状态 正常 本月应还 100.00"
        )
    detail_lines.append("本页为合成测试样本，仅用于验证向量库抽取链路，请勿用于真实业务")
    page2.insert_text((50, 50), "\n".join(detail_lines), fontname="china-s")
    page3 = doc.new_page()
    page3.insert_text(
        (50, 50),
        "查询记录\n2025-01-01 某银行 贷款审批\n2025-01-02 某银行 贷后管理\n"
        "本人声明：本页为合成测试样本\n异议标注：无",
        fontname="china-s",
    )
    data = doc.tobytes()
    doc.close()
    return data


def test_report_generated_from_vector(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    app = create_app(
        settings, llm_client=FakeLLM(valid_response()), embedder=FakeEmbedder()
    )
    with TestClient(app) as client:
        resp = client.post(
            "/v1/jobs",
            files={"file": ("report.pdf", long_pdf(), "application/pdf")},
            headers=USER,
        )
        job_id = resp.json()["job_id"]
        detail = client.get(f"/v1/jobs/{job_id}", headers=USER).json()
    assert detail["status"] == "succeeded"

    conn = sqlite3.connect(tmp_path / "recognition.db")
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT summary FROM reports WHERE job_id = ?", (job_id,)
        ).fetchone()
        units = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE job_id = ? AND section LIKE '结构化:%'",
            (job_id,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert json.loads(row["summary"])["mode"] == "rag"
    assert units > 0
