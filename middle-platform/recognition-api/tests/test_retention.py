"""卡 5：留存清理与审计。"""

from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.db import connect, init_db
from app.jobs import insert_job, new_job_id
from app.retention import cleanup_expired


def make_settings(tmp_path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path)


def seed_job(conn, tmp_path, age_hours: float, *, stored: bool = True) -> tuple[str, object]:
    job_id = new_job_id()
    path = tmp_path / "uploads" / f"{job_id}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    if stored:
        path.write_bytes(b"%PDF-1.4 synthetic")
    insert_job(
        conn,
        job_id=job_id,
        user_id="user-a",
        file_hash=f"hash-{job_id}",
        original_name="report.pdf",
        page_count=1,
        stored_path=str(path),
    )
    created = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat(
        timespec="seconds"
    )
    conn.execute("UPDATE jobs SET created_at = ? WHERE id = ?", (created, job_id))
    conn.commit()
    return job_id, path


def test_pdf_deleted_after_retention_but_job_kept(tmp_path):
    init_db(tmp_path / "recognition.db")
    conn = connect(tmp_path / "recognition.db")
    try:
        job_id, path = seed_job(conn, tmp_path, age_hours=25)
        stats = cleanup_expired(conn, make_settings(tmp_path))
        row = conn.execute(
            "SELECT stored_path FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
        audits = conn.execute(
            "SELECT action FROM audit WHERE job_id = ?", (job_id,)
        ).fetchall()
    finally:
        conn.close()

    assert stats["pdf_deleted"] == 1
    assert not path.exists()
    assert row is not None and row[0] is None
    assert [item[0] for item in audits] == ["retention_purge_pdf"]


def test_expired_result_deleted_with_audit(tmp_path):
    init_db(tmp_path / "recognition.db")
    conn = connect(tmp_path / "recognition.db")
    try:
        job_id, path = seed_job(conn, tmp_path, age_hours=24 * 31)
        conn.execute(
            "INSERT INTO reports (job_id, schema_version, summary, created_at) "
            "VALUES (?, '2.0', '{}', '2026-12-08T00:00:00+00:00')",
            (job_id,),
        )
        conn.execute(
            "INSERT INTO fields (job_id, field_key, status, created_at) "
            "VALUES (?, 'name', 'ok', '2026-12-08T00:00:00+00:00')",
            (job_id,),
        )
        conn.commit()

        stats = cleanup_expired(conn, make_settings(tmp_path))
        job = conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone()
        report = conn.execute(
            "SELECT 1 FROM reports WHERE job_id = ?", (job_id,)
        ).fetchone()
        field = conn.execute(
            "SELECT 1 FROM fields WHERE job_id = ?", (job_id,)
        ).fetchone()
        audits = conn.execute(
            "SELECT action FROM audit WHERE job_id = ?", (job_id,)
        ).fetchall()
    finally:
        conn.close()

    assert stats["jobs_deleted"] == 1
    assert not path.exists()
    assert job is None and report is None and field is None
    assert audits[-1][0] == "retention_delete"


def test_recent_job_untouched(tmp_path):
    init_db(tmp_path / "recognition.db")
    conn = connect(tmp_path / "recognition.db")
    try:
        job_id, path = seed_job(conn, tmp_path, age_hours=1)
        stats = cleanup_expired(conn, make_settings(tmp_path))
        exists = conn.execute(
            "SELECT 1 FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
    finally:
        conn.close()

    assert stats == {"pdf_deleted": 0, "jobs_deleted": 0}
    assert path.exists() and exists is not None


def test_path_outside_upload_dir_not_deleted(tmp_path):
    init_db(tmp_path / "recognition.db")
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4 synthetic")
    conn = connect(tmp_path / "recognition.db")
    try:
        job_id = new_job_id()
        insert_job(
            conn,
            job_id=job_id,
            user_id="user-a",
            file_hash="hash-outside",
            original_name="outside.pdf",
            page_count=1,
            stored_path=str(outside),
        )
        created = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(
            timespec="seconds"
        )
        conn.execute("UPDATE jobs SET created_at = ? WHERE id = ?", (created, job_id))
        conn.commit()
        stats = cleanup_expired(conn, make_settings(tmp_path))
    finally:
        conn.close()

    assert stats["pdf_deleted"] == 0
    assert outside.exists()
