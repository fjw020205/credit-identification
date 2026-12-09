"""留存清理：原始 PDF 24 小时、结构化结果 30 天。

启动时与每次任务结束后各跑一次；删除动作写审计，审计记录本身不随任务删除。
"""

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Settings
from .jobs import now_iso
from .storage import StorageProvider, build_storage

logger = logging.getLogger(__name__)


def _cutoff(now: datetime, **delta) -> str:
    return (now - timedelta(**delta)).isoformat(timespec="seconds")


def safe_unlink(stored_path: str | None, upload_dir: Path) -> bool:
    """只删除上传目录内的文件，避免数据库里的脏路径误删其他文件。"""
    if not stored_path:
        return False
    path = Path(stored_path).resolve()
    try:
        path.relative_to(upload_dir.resolve())
    except ValueError:
        logger.warning("留存清理：路径不在上传目录内，跳过 %s", stored_path)
        return False
    if not path.exists():
        return False
    try:
        path.unlink()
        return True
    except OSError as exc:
        logger.warning("留存清理：删除文件失败 %s（%s）", stored_path, exc)
        return False


def _audit(conn: sqlite3.Connection, job_id: str | None, action: str, detail: str) -> None:
    conn.execute(
        "INSERT INTO audit (job_id, actor, action, ip, detail, created_at) "
        "VALUES (?, 'system', ?, NULL, ?, ?)",
        (job_id, action, detail, now_iso()),
    )


def cleanup_expired(
    conn: sqlite3.Connection,
    cfg: Settings,
    now: datetime | None = None,
    storage: StorageProvider | None = None,
) -> dict[str, int]:
    """按留存配置删除过期 PDF 与结果，返回删除计数。"""
    storage = storage or build_storage(cfg)
    now = now or datetime.now(timezone.utc)
    pdf_cutoff = _cutoff(now, hours=cfg.retention_pdf_hours)
    result_cutoff = _cutoff(now, days=cfg.retention_result_days)
    stats = {"pdf_deleted": 0, "jobs_deleted": 0}

    # 先删过期 PDF，保留结果
    rows = conn.execute(
        "SELECT id, stored_path FROM jobs "
        "WHERE stored_path IS NOT NULL AND created_at < ?",
        (pdf_cutoff,),
    ).fetchall()
    for row in rows:
        if storage.delete(row["stored_path"]):
            conn.execute("UPDATE jobs SET stored_path = NULL WHERE id = ?", (row["id"],))
            _audit(conn, row["id"], "retention_purge_pdf", "原始 PDF 超过留存期")
            stats["pdf_deleted"] += 1

    # 再删过期任务及其结果（pages/reports/fields/usage 级联）
    rows = conn.execute(
        "SELECT id, stored_path FROM jobs WHERE created_at < ?", (result_cutoff,)
    ).fetchall()
    for row in rows:
        storage.delete(row["stored_path"])
        index_path = cfg.index_dir / f"{row['id']}.faiss"
        if index_path.exists():
            try:
                index_path.unlink()
            except OSError as exc:
                logger.warning("留存清理：删除索引失败 %s（%s）", index_path, exc)
        conn.execute("DELETE FROM jobs WHERE id = ?", (row["id"],))
        _audit(conn, row["id"], "retention_delete", "结构化结果超过留存期")
        stats["jobs_deleted"] += 1

    conn.commit()
    return stats
