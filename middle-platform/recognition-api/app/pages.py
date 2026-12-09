"""pages 表操作：保存逐页文本与来源。"""

import sqlite3
from dataclasses import dataclass

from .jobs import now_iso


@dataclass(frozen=True)
class StoredPage:
    page: int
    text: str
    source: str  # text / ocr
    bbox: str | None


@dataclass(frozen=True)
class StoredOCRLine:
    page: int
    line_no: int
    text: str
    confidence: float | None
    left: float | None = None
    top: float | None = None
    width: float | None = None
    height: float | None = None


def replace_pages(
    conn: sqlite3.Connection, job_id: str, pages: list[StoredPage]
) -> None:
    """整份覆盖某任务的页数据，避免重复处理留下脏页。"""
    conn.execute("DELETE FROM pages WHERE job_id = ?", (job_id,))
    ts = now_iso()
    conn.executemany(
        "INSERT INTO pages (job_id, page, text, source, bbox, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [(job_id, p.page, p.text, p.source, p.bbox, ts) for p in pages],
    )


def list_pages(conn: sqlite3.Connection, job_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT page, text, source, bbox FROM pages WHERE job_id = ? ORDER BY page",
        (job_id,),
    ).fetchall()


def replace_ocr_lines(
    conn: sqlite3.Connection, job_id: str, lines: list[StoredOCRLine]
) -> None:
    """整份覆盖某任务的 OCR 逐行明细。"""
    conn.execute("DELETE FROM ocr_lines WHERE job_id = ?", (job_id,))
    if not lines:
        return
    ts = now_iso()
    conn.executemany(
        "INSERT INTO ocr_lines "
        "(job_id, page, line_no, text, confidence, left, top, width, height, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                job_id,
                line.page,
                line.line_no,
                line.text,
                line.confidence,
                line.left,
                line.top,
                line.width,
                line.height,
                ts,
            )
            for line in lines
        ],
    )


def list_ocr_lines(conn: sqlite3.Connection, job_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT page, line_no, text, confidence, left, top, width, height "
        "FROM ocr_lines WHERE job_id = ? ORDER BY page, line_no",
        (job_id,),
    ).fetchall()
