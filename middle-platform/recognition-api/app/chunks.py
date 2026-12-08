"""chunks 表操作：报告文本块与向量 id 的映射。"""

import sqlite3

from .jobs import now_iso
from .sections import SectionBlock


def replace_chunks(
    conn: sqlite3.Connection, job_id: str, blocks: list[SectionBlock]
) -> list[tuple[int, SectionBlock]]:
    conn.execute("DELETE FROM chunks WHERE job_id = ?", (job_id,))
    return insert_chunks(conn, job_id, blocks)


def insert_chunks(
    conn: sqlite3.Connection, job_id: str, blocks: list[SectionBlock]
) -> list[tuple[int, SectionBlock]]:
    ts = now_iso()
    pairs: list[tuple[int, SectionBlock]] = []
    for block in blocks:
        cursor = conn.execute(
            "INSERT INTO chunks (job_id, page, section, text, embedding_id, created_at) "
            "VALUES (?, ?, ?, ?, NULL, ?)",
            (job_id, block.page, block.section, block.text, ts),
        )
        pairs.append((int(cursor.lastrowid), block))
    return pairs


def update_embedding_ids(conn: sqlite3.Connection, ids: list[int]) -> None:
    conn.executemany(
        "UPDATE chunks SET embedding_id = ? WHERE id = ?",
        [(chunk_id, chunk_id) for chunk_id in ids],
    )


def list_chunks(conn: sqlite3.Connection, job_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, page, section, text FROM chunks WHERE job_id = ? ORDER BY id",
        (job_id,),
    ).fetchall()
