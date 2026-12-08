r"""PDF → 百度 OCR（原始 JSON）→ DeepSeek 分析 → 结构化报告 JSON。

与 recognition-api 主流程的区别：这里把 OCR 返回的逐行 JSON（含置信度）
直接交给模型，而不是拼接成整段原文；原始 JSON 同时落盘留证。

用法（在 recognition-api 目录下）：
    .\.venv\Scripts\python.exe scripts\ocr_json_pipeline.py "..\docs\征信报告公开样本_本人版.pdf"
    ... --pages 1-5 --out-dir ..\data\ocr_runs --with-bbox
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf
import httpx

from app.config import Settings
from app.errors import ApiError
from app.extract import _normalize_report, _system_prompt
from app.llm import DeepSeekClient
from app.ocr import BaiduOCRProvider, _BAIDU_OCR_URL
from app.validate import validate_fields


def parse_pages(text: str | None, total: int) -> list[int]:
    if not text:
        return list(range(1, total + 1))
    pages: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            pages.extend(range(int(start), int(end) + 1))
        elif part:
            pages.append(int(part))
    return [page for page in pages if 1 <= page <= total]


def compact_payload(pages_json: dict[int, dict], with_bbox: bool) -> dict:
    """给模型的输入：保留页码与逐行文字，默认不送 bbox，控制 token。"""
    pages = []
    for number in sorted(pages_json):
        blocks = pages_json[number]["blocks"]
        lines = [block["words"] for block in blocks if block["words"].strip()]
        confidences = [
            float(block["probability"].get("average"))
            for block in blocks
            if block.get("probability", {}).get("average") is not None
        ]
        item = {
            "page": number,
            "min_conf": round(min(confidences), 4) if confidences else None,
            "lines": lines,
        }
        if with_bbox:
            item["blocks"] = blocks
        pages.append(item)
    return {"pages": pages}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("../data/ocr_runs"))
    parser.add_argument("--pages", help="如 1-5 或 1,3,5；默认全部")
    parser.add_argument("--max-pages", type=int, default=30)
    parser.add_argument("--with-bbox", action="store_true")
    args = parser.parse_args()

    cfg = Settings()
    if cfg.baidu_ocr_api_key is None or cfg.baidu_ocr_secret_key is None:
        print("缺少 BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY，请写入 .env")
        return 2
    if cfg.deepseek_api_key is None:
        print("缺少 DEEPSEEK_API_KEY，无法分析")
        return 2

    with pymupdf.open(args.pdf) as doc:
        total = doc.page_count
    pages = parse_pages(args.pages, total)
    if len(pages) > args.max_pages:
        print(f"页数 {len(pages)} 超过上限 {args.max_pages}，请用 --pages 缩小范围")
        return 2

    provider = BaiduOCRProvider(
        cfg.baidu_ocr_api_key.get_secret_value(),
        cfg.baidu_ocr_secret_key.get_secret_value(),
    )
    started = time.time()
    try:
        pages_json = provider.ocr_pdf_json(args.pdf, pages)
    except ApiError as exc:
        print(f"OCR 失败：{exc.code} {exc.message}")
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.pdf.stem
    ocr_path = args.out_dir / f"{stem}_ocr.json"
    ocr_path.write_text(
        json.dumps(
            {
                "source": str(args.pdf),
                "endpoint": _BAIDU_OCR_URL,
                "pages": [pages_json[number] for number in sorted(pages_json)],
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    payload = compact_payload(pages_json, args.with_bbox)
    user_prompt = (
        "下面是百度 OCR 返回的逐行 JSON（page=页码，min_conf=该页最低行置信度，"
        "lines=按版面顺序的文字行）。请按 skill 抽取，表格按 lines 顺序还原；"
        "低置信度行也要参与判断，不要丢行。术语/还款状态说明要按“符号 + 释义”成对输出，"
        "definition 不超过 60 字，不要把单个符号拆成多条。"
        "值为 null 的字段可以省略不写（数组必须完整），控制输出长度。\n\n"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    )
    client = DeepSeekClient(
        cfg.deepseek_api_key.get_secret_value(),
        cfg.deepseek_base_url,
        cfg.model,
    )
    try:
        data = client.complete_json(_system_prompt(), user_prompt)
    except ApiError as exc:
        print(f"模型分析失败：{exc.code} {exc.message}")
        return 1
    if data.get("error") == "invalid_input":
        print("模型判断不是二代征信报告")
        return 1

    report = _normalize_report(data)
    evidence = data.get("field_evidence") or {}
    fields, warnings = validate_fields(evidence, len(pages), report)
    report_path = args.out_dir / f"{stem}_report.json"
    report_path.write_text(
        json.dumps(
            {
                "source": str(args.pdf),
                "schema_version": report["report_meta"].get("schema_version"),
                "report": report,
                "fields": fields,
                "warnings": warnings,
                "ocr_json": str(ocr_path),
                "usage": getattr(client, "last_usage", None),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    blocks = sum(len(pages_json[n]["blocks"]) for n in pages_json)
    print(f"OCR 页数 {len(pages_json)}，行数 {blocks}，耗时 {time.time() - started:.1f}s")
    for key in (
        "credit_details",
        "recovery_records",
        "guarantee_records",
        "public_records",
        "query_records",
        "declarations",
        "glossary",
    ):
        print(f"  {key}: {len(report.get(key) or [])}")
    print(f"警告 {len(warnings)}: {warnings}")
    print(f"OCR JSON: {ocr_path}")
    print(f"报告 JSON: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
