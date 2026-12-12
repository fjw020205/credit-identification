"""reports / fields 表操作：保存抽取结果与字段证据。"""

import json
import sqlite3
from typing import Any

from .jobs import now_iso


def save_report(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    schema_version: str,
    report: dict,
    sections: list[dict],
    fields: dict[str, dict],
    warnings: list[str],
    mode: str,
) -> None:
    summary = json.dumps(
        {
            "report": report,
            "sections": sections,
            "warnings": warnings,
            "mode": mode,
        },
        ensure_ascii=False,
    )
    conn.execute(
        """
        INSERT INTO reports (job_id, schema_version, summary, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(job_id) DO UPDATE SET
            schema_version = excluded.schema_version,
            summary = excluded.summary,
            created_at = excluded.created_at
        """,
        (job_id, schema_version, summary, now_iso()),
    )

    conn.execute("DELETE FROM fields WHERE job_id = ?", (job_id,))
    ts = now_iso()
    conn.executemany(
        "INSERT INTO fields (job_id, field_key, value, raw, page, bbox, status, "
        "confidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                job_id,
                key,
                _text_value(item.get("value")),
                json.dumps(item, ensure_ascii=False),
                item.get("page"),
                None,
                item.get("status", "missing"),
                item.get("confidence", 0.0),
                ts,
            )
            for key, item in fields.items()
        ],
    )


def _text_value(value: Any) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


def append_warnings(conn: sqlite3.Connection, job_id: str, extra: list[str]) -> None:
    """给已保存的结果补充识别提示（OCR 低置信度存完页之后才知道条数）。"""
    if not extra:
        return
    row = get_report(conn, job_id)
    if row is None:
        return
    summary = json.loads(row["summary"] or "{}")
    warnings = list(summary.get("warnings") or [])
    for item in extra:
        if item not in warnings:
            warnings.append(item)
    summary["warnings"] = warnings
    conn.execute(
        "UPDATE reports SET summary = ? WHERE job_id = ?",
        (json.dumps(summary, ensure_ascii=False), job_id),
    )


def get_report(conn: sqlite3.Connection, job_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT job_id, schema_version, summary, created_at FROM reports WHERE job_id = ?",
        (job_id,),
    ).fetchone()


def list_fields(conn: sqlite3.Connection, job_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT field_key, raw, page, status, confidence FROM fields "
        "WHERE job_id = ? ORDER BY id",
        (job_id,),
    ).fetchall()
    result = []
    for row in rows:
        evidence = json.loads(row["raw"]) if row["raw"] else {"value": None}
        evidence["status"] = row["status"]
        evidence["confidence"] = row["confidence"]
        evidence["page"] = row["page"]
        result.append({"field_key": row["field_key"], **evidence})
    return result


def save_usage(conn: sqlite3.Connection, job_id: str, usage: dict) -> None:
    conn.execute(
        "INSERT INTO usage (job_id, model, prompt_tokens, completion_tokens, "
        "latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            job_id,
            usage.get("model"),
            int(usage.get("prompt_tokens") or 0),
            int(usage.get("completion_tokens") or 0),
            int(usage.get("latency_ms") or 0),
            now_iso(),
        ),
    )


def get_usage(conn: sqlite3.Connection, job_id: str) -> dict:
    row = conn.execute(
        "SELECT model, SUM(prompt_tokens), SUM(completion_tokens), MAX(latency_ms) "
        "FROM usage WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    if row is None or row[0] is None:
        return {
            "model": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "latency_ms": 0,
        }
    return {
        "model": row[0],
        "prompt_tokens": row[1] or 0,
        "completion_tokens": row[2] or 0,
        "latency_ms": row[3] or 0,
    }
