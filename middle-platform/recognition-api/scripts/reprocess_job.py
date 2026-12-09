r"""用当前提示词重跑已有任务的抽取，刷新字段与结构化单元。

用途：改了提示词或 Schema 后，不必重新上传 PDF，直接让老任务按向量库重新生成报告。
    python scripts/reprocess_job.py --job-id j_xxx
    python scripts/reprocess_job.py --job-id j_xxx --docs-out ..\docs\xxx.json
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.config import Settings
from app.embeddings import get_embedder
from app.llm import DeepSeekClient
from app.rag_extract import extract_from_vector
from app.reports import list_fields, save_report
from app.units import index_report_units


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--docs-out", type=Path)
    args = parser.parse_args()

    cfg = Settings()
    if cfg.deepseek_api_key is None:
        print("未配置 DEEPSEEK_API_KEY", file=sys.stderr)
        return 2

    with db.connect(cfg.resolved_db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM pages WHERE job_id = ?", (args.job_id,)
        ).fetchone()
        page_count = row[0] if row else 0
        if not page_count:
            print(f"任务 {args.job_id} 没有页面数据，先重新上传 PDF", file=sys.stderr)
            return 2

        embedder = get_embedder(cfg)
        client = DeepSeekClient(
            cfg.deepseek_api_key.get_secret_value(),
            cfg.deepseek_base_url,
            cfg.model,
        )
        report, fields, warnings = extract_from_vector(
            conn, args.job_id, page_count, cfg, embedder, client
        )
        save_report(
            conn,
            args.job_id,
            schema_version=str(report["report_meta"].get("schema_version") or "2.2"),
            report=report,
            sections=[],
            fields=fields,
            warnings=warnings,
            mode="rag",
        )
        conn.commit()
        ok = index_report_units(conn, args.job_id, report, cfg, embedder)
        print("job", args.job_id, "mode", "rag", "units_indexed", ok)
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
        print("warnings", warnings)
        for item in list_fields(conn, args.job_id):
            print(
                item["field_key"],
                item.get("value"),
                "page", item.get("page"),
                item.get("status"),
                item.get("confidence"),
            )
        usage = getattr(client, "usage_totals", None) or getattr(client, "last_usage", None)

    if args.docs_out:
        docs = {
            "job_id": args.job_id,
            "status": "succeeded",
            "schema_version": report["report_meta"].get("schema_version") or "2.2",
            "fields": fields,
            "sections": [],
            "warnings": warnings,
            "report": report,
            "mode": "rag",
            "usage": usage,
        }
        args.docs_out.write_text(
            json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("docs", args.docs_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
