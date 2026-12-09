"""SQLite 初始化与连接。

MVP 阶段用本地 SQLite；表结构按规格里的 jobs / reports / fields / citations / usage / audit。
"""

import sqlite3
from pathlib import Path

SCHEMA_VERSION = "0.1"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    file_hash     TEXT NOT NULL,
    original_name TEXT,
    stored_path   TEXT,
    status        TEXT NOT NULL DEFAULT 'queued',
    progress      INTEGER NOT NULL DEFAULT 0,
    error_code    TEXT,
    error_message TEXT,
    page_count    INTEGER,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (user_id, file_hash)
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS reports (
    job_id         TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    schema_version TEXT NOT NULL,
    summary        TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fields (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    field_key  TEXT NOT NULL,
    value      TEXT,
    raw        TEXT,
    page       INTEGER,
    bbox       TEXT,
    status     TEXT NOT NULL DEFAULT 'missing',
    confidence REAL,
    created_at TEXT NOT NULL,
    UNIQUE (job_id, field_key)
);

CREATE TABLE IF NOT EXISTS pages (
    job_id     TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    page       INTEGER NOT NULL,
    text       TEXT NOT NULL,
    source     TEXT NOT NULL,
    bbox       TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (job_id, page)
);

CREATE TABLE IF NOT EXISTS ocr_lines (
    job_id     TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    page       INTEGER NOT NULL,
    line_no    INTEGER NOT NULL,
    text       TEXT NOT NULL,
    confidence REAL,
    left       REAL,
    top        REAL,
    width      REAL,
    height     REAL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (job_id, page, line_no)
);
CREATE INDEX IF NOT EXISTS idx_ocr_lines_job ON ocr_lines(job_id);

CREATE TABLE IF NOT EXISTS chunks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    page         INTEGER NOT NULL,
    section      TEXT,
    text         TEXT NOT NULL,
    embedding_id INTEGER,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_job ON chunks(job_id);

CREATE TABLE IF NOT EXISTS extract_samples (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       TEXT NOT NULL,
    raw_snippet  TEXT NOT NULL,
    clean_text   TEXT NOT NULL,
    fields_json  TEXT NOT NULL,
    confidence   REAL,
    validated_by TEXT,
    embedding_id INTEGER,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_samples_job ON extract_samples(job_id);

CREATE TABLE IF NOT EXISTS citations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    page       INTEGER NOT NULL,
    text       TEXT NOT NULL,
    bbox       TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_citations_job ON citations(job_id, page);

CREATE TABLE IF NOT EXISTS usage (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    model             TEXT,
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms        INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT,
    actor      TEXT,
    action     TEXT NOT NULL,
    ip         TEXT,
    detail     TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_job ON audit(job_id);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(_SCHEMA_SQL)
        _migrate(conn)
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO NOTHING",
            (SCHEMA_VERSION,),
        )


def _migrate(conn: sqlite3.Connection) -> None:
    """把卡 1 建的旧库补齐到当前结构；只加列，不动数据。"""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
    if "progress" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN progress INTEGER NOT NULL DEFAULT 0")
    if "stored_path" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN stored_path TEXT")


def check_db(db_path: Path) -> None:
    """健康检查用：能连上并读到 schema 版本即视为正常，异常向上抛。"""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
    if row is None:
        raise RuntimeError("schema_meta 缺少 schema_version")
