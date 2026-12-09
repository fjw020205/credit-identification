"""备份 recognition.db 并做恢复校验。

用法：
    python scripts/backup_db.py
    python scripts/backup_db.py --keep 7
    python scripts/backup_db.py --restore-check-only
"""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings

TABLES = ("jobs", "pages", "reports", "chunks", "fields")


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    result: dict[str, int] = {}
    for table in TABLES:
        try:
            result[table] = conn.execute(f"SELECT COUNT(1) FROM {table}").fetchone()[0]
        except sqlite3.OperationalError:
            result[table] = -1
    return result


def verify(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(path)
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"备份完整性校验失败：{check}")
        return counts(conn)
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", type=int, default=7)
    parser.add_argument("--restore-check-only", action="store_true")
    args = parser.parse_args()

    cfg = Settings()
    source = cfg.resolved_db_path
    backup_dir = source.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    if not args.restore_check_only:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = backup_dir / f"recognition-{stamp}.db"
        src = sqlite3.connect(source)
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        print("backup", target)
        print("counts", verify(target))

        backups = sorted(backup_dir.glob("recognition-*.db"))
        for old in backups[: max(0, len(backups) - args.keep)]:
            old.unlink()
            print("pruned", old.name)

    latest = sorted(backup_dir.glob("recognition-*.db"))
    if not latest:
        print("没有可用备份", file=sys.stderr)
        return 2
    restored = verify(latest[-1])
    current = verify(source)
    print("restore_check", latest[-1].name, restored)
    print("current", current)
    if restored != current:
        print("恢复校验不一致", file=sys.stderr)
        return 1
    print("restore_check_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
