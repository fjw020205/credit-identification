"""任务表操作：创建、读取、状态机、审计。

状态只允许 queued → processing → succeeded / failed；queued 超时可直接 failed。
"""

import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

ALLOWED_TRANSITIONS = {
    "queued": {"processing", "failed"},
    "processing": {"succeeded", "failed"},
    "succeeded": set(),
    "failed": set(),
}
ACTIVE_STATUSES = ("queued", "processing")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_job_id() -> str:
    return "j_" + uuid4().hex[:16]


def find_by_hash(
    conn: sqlite3.Connection, user_id: str, file_hash: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM jobs WHERE user_id = ? AND file_hash = ?",
        (user_id, file_hash),
    ).fetchone()


def user_has_active_job(conn: sqlite3.Connection, user_id: str) -> bool:
    placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
    row = conn.execute(
        f"SELECT 1 FROM jobs WHERE user_id = ? AND status IN ({placeholders}) LIMIT 1",
        (user_id, *ACTIVE_STATUSES),
    ).fetchone()
    return row is not None


def insert_job(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    user_id: str,
    file_hash: str,
    original_name: str,
    page_count: int,
    stored_path: str,
) -> None:
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO jobs (
            id, user_id, file_hash, original_name, stored_path,
            status, progress, page_count, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?)
        """,
        (job_id, user_id, file_hash, original_name, stored_path, page_count, ts, ts),
    )


def get_job(conn: sqlite3.Connection, job_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def clear_job_artifacts(conn: sqlite3.Connection, job_id: str) -> None:
    """清空任务结果与检索产物，供失败任务重跑；审计记录保留。"""
    for table in (
        "reports",
        "fields",
        "pages",
        "chunks",
        "citations",
        "usage",
        "extract_samples",
    ):
        conn.execute(f"DELETE FROM {table} WHERE job_id = ?", (job_id,))


def reset_for_retry(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    original_name: str,
    page_count: int,
    stored_path: str,
) -> None:
    """把失败任务重置为 queued；created_at 重置为本次重试时间。"""
    ts = now_iso()
    conn.execute(
        """
        UPDATE jobs SET original_name = ?, stored_path = ?, status = 'queued',
            progress = 0, error_code = NULL, error_message = NULL,
            page_count = ?, created_at = ?, updated_at = ?
        WHERE id = ? AND status = 'failed'
        """,
        (original_name, stored_path, page_count, ts, ts, job_id),
    )


def set_progress(conn: sqlite3.Connection, job_id: str, progress: int) -> None:
    """仅推进进度，不改状态；供处理中任务按阶段回报。"""
    conn.execute(
        "UPDATE jobs SET progress = ?, updated_at = ? WHERE id = ? AND status = 'processing'",
        (progress, now_iso(), job_id),
    )


def transition(
    conn: sqlite3.Connection,
    job_id: str,
    to_status: str,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
    progress: int | None = None,
) -> None:
    row = get_job(conn, job_id)
    if row is None:
        raise KeyError(f"任务不存在: {job_id}")
    current = row["status"]
    if to_status not in ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(f"非法状态流转: {current} -> {to_status}")

    fields = ["status = ?", "updated_at = ?", "error_code = ?", "error_message = ?"]
    values = [to_status, now_iso(), error_code, error_message]
    if progress is not None:
        fields.append("progress = ?")
        values.append(progress)
    conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", (*values, job_id))


def add_audit(
    conn: sqlite3.Connection,
    *,
    job_id: str | None,
    actor: str,
    action: str,
    ip: str | None,
    detail: str | None = None,
) -> int:
    cursor = conn.execute(
        "INSERT INTO audit (job_id, actor, action, ip, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, actor, action, ip, detail, now_iso()),
    )
    # 返回审计流水号：导出文件会把流水号印在页脚，便于回查是谁在何时导出
    return int(cursor.lastrowid or 0)
