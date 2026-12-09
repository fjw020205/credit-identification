"""为缺少 FAISS 索引的旧任务回填向量索引。

用法：
    python scripts/backfill_index.py            # 只补缺失的索引
    python scripts/backfill_index.py --all      # 全量重建
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.config import Settings
from app.embeddings import get_embedder
from app.indexing import rebuild_job_index


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="全量重建，不只补缺失")
    args = parser.parse_args()

    cfg = Settings()
    with db.connect(cfg.resolved_db_path) as conn:
        rows = conn.execute(
            "SELECT p.job_id, COUNT(*) AS pages, "
            "(SELECT COUNT(*) FROM chunks c WHERE c.job_id = p.job_id) AS chunks "
            "FROM pages p GROUP BY p.job_id ORDER BY p.job_id"
        ).fetchall()
        if not rows:
            print("没有可回填的任务")
            return 0
        embedder = get_embedder(cfg)
        rebuilt = 0
        skipped = 0
        empty = 0
        failed = 0
        for row in rows:
            job_id = row["job_id"]
            if not row["chunks"]:
                empty += 1
                print(f"{job_id} 跳过（没有切块，任务可能未完成）")
                continue
            index_path = cfg.index_dir / f"{job_id}.faiss"
            if index_path.exists() and not args.all:
                skipped += 1
                continue
            ok = rebuild_job_index(conn, job_id, cfg, embedder)
            if ok:
                rebuilt += 1
                print(f"{job_id} 已重建（{row['pages']} 页）")
            else:
                failed += 1
                print(f"{job_id} 重建失败（向量不可用）")
        print(f"完成：重建 {rebuilt}，跳过 {skipped}，无切块 {empty}，失败 {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
