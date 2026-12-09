"""清理指定任务及其页面、报告、字段、索引和上传文件。

默认只预览；加 --apply 才删除。用于清理早期验证任务。

    python scripts/cleanup_jobs.py --ids j_a,j_b
    python scripts/cleanup_jobs.py --ids j_a,j_b --apply
"""

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings

TABLES = ("fields", "chunks", "pages", "reports", "jobs")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ids", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()

    ids = [item.strip() for item in args.ids.split(",") if item.strip()]
    cfg = Settings()
    conn = sqlite3.connect(cfg.resolved_db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, user_id, status, created_at, page_count FROM jobs WHERE id IN ("
        + ",".join("?" for _ in ids)
        + ")",
        ids,
    ).fetchall()
    found = {row["id"] for row in rows}
    missing = [item for item in ids if item not in found]
    summary = [dict(row) for row in rows]
    print("found", len(summary))
    for row in summary:
        print(row)
    if missing:
        print("not_found", missing)

    if args.archive:
        args.archive.write_text(
            json.dumps(
                {"archived_at": datetime.now().isoformat(), "jobs": summary},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("archive", args.archive)

    if not args.apply:
        print("dry_run（加 --apply 才会删除）")
        return 0

    for job_id in found:
        (cfg.data_dir / "uploads" / f"{job_id}.pdf").unlink(missing_ok=True)
        (cfg.index_dir / f"{job_id}.faiss").unlink(missing_ok=True)
    for table in TABLES:
        conn.execute(
            f"DELETE FROM {table} WHERE "
            + ("id" if table == "jobs" else "job_id")
            + " IN ("
            + ",".join("?" for _ in found)
            + ")",
            list(found),
        )
    conn.commit()
    conn.close()
    print("deleted", sorted(found))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
