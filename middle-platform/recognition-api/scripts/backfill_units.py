"""为已有报告补建结构化单元索引（不重新跑抽取，不调模型）。

用法：
    python scripts/backfill_units.py                 # 全部已有报告
    python scripts/backfill_units.py --job-id j_xxx  # 指定任务
"""

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.config import Settings
from app.embeddings import get_embedder
from app.units import index_report_units

logging.basicConfig(level=logging.INFO)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", action="append", dest="job_ids")
    args = parser.parse_args()

    cfg = Settings()
    cfg.ensure_dirs()
    embedder = get_embedder(cfg)
    with db.connect(cfg.resolved_db_path) as conn:
        job_ids = args.job_ids or [
            row["job_id"] for row in conn.execute("SELECT job_id FROM reports")
        ]
        for job_id in job_ids:
            row = conn.execute(
                "SELECT summary FROM reports WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                print(job_id, "skip: 没有报告")
                continue
            report = json.loads(row["summary"]).get("report") or {}
            ok = index_report_units(conn, job_id, report, cfg, embedder)
            print(job_id, "units_ok" if ok else "units_written_bm25_only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
