"""GET /health 与 SQLite 初始化。"""

import sqlite3

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def build_client(tmp_path) -> TestClient:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    return TestClient(create_app(settings))


def test_health_returns_200(tmp_path):
    with build_client(tmp_path) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["data_boundary"] == "hybrid"
    assert body["vector_store"] == "faiss"
    assert body["ocr_provider"] == "baidu"


def test_init_db_creates_tables(tmp_path):
    with build_client(tmp_path) as client:
        assert client.get("/health").status_code == 200

    db_file = tmp_path / "recognition.db"
    assert db_file.exists()

    conn = sqlite3.connect(db_file)
    try:
        names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        version = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert {"jobs", "reports", "fields", "citations", "usage", "audit"} <= names
    assert version == "0.1"
