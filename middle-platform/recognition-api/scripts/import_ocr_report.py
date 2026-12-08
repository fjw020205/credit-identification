r"""把 OCR JSON 流程产出的报告导入现有任务，供 Agent/UI 查询。

用途：验证“OCR JSON → DeepSeek”的结果在聊天里的展示，不重复跑模型。
    python scripts/import_ocr_report.py ..\data\ocr_runs\xxx_report.json --job-id j_xxx
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.config import Settings
from app.embeddings import get_embedder
from app.reports import save_report
from app.units import index_report_units


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report_json", type=Path)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--docs-out", type=Path)
    args = parser.parse_args()

    payload = json.loads(args.report_json.read_text(encoding="utf-8"))
    report = payload["report"]
    fields = payload.get("fields") or {}
    warnings = payload.get("warnings") or []
    schema_version = report.get("report_meta", {}).get("schema_version") or "2.2"

    cfg = Settings()
    with db.connect(cfg.resolved_db_path) as conn:
        save_report(
            conn,
            args.job_id,
            schema_version=schema_version,
            report=report,
            sections=[],
            fields=fields,
            warnings=warnings,
            mode="ocr_json",
        )
        conn.commit()
        ok = index_report_units(conn, args.job_id, report, cfg, get_embedder(cfg))
        print("job", args.job_id, "units_indexed", ok)
        print(
            "counts",
            {
                key: len(report.get(key) or [])
                for key in (
                    "credit_details",
                    "recovery_records",
                    "guarantee_records",
                    "public_records",
                    "query_records",
                    "declarations",
                    "glossary",
                )
            },
        )

    if args.docs_out:
        docs = {
            "job_id": args.job_id,
            "status": "succeeded",
            "schema_version": schema_version,
            "fields": fields,
            "sections": [],
            "warnings": warnings,
            "report": report,
            "mode": "ocr_json",
            "usage": payload.get("usage"),
        }
        args.docs_out.write_text(
            json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("docs", args.docs_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
