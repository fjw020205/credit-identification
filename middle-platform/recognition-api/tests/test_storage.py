"""对象存储适配层：本地、MinIO 引用与配置校验。"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.storage import LocalStorage, MinioStorage, build_storage


def test_local_storage_roundtrip_and_boundary(tmp_path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    storage = LocalStorage(upload_dir)
    tmp_file = tmp_path / ".tmp.pdf"
    tmp_file.write_bytes(b"%PDF-1.4")

    ref = storage.save(tmp_file, "j_test")
    assert ref.startswith("local:")
    assert storage.materialize(ref).read_bytes() == b"%PDF-1.4"
    assert storage.delete(ref) is True
    assert not (upload_dir / "j_test.pdf").exists()

    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"x")
    assert storage.delete(str(outside)) is False
    assert outside.exists()


def test_local_storage_reads_legacy_absolute_path(tmp_path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    legacy = upload_dir / "j_legacy.pdf"
    legacy.write_bytes(b"%PDF-1.4")
    storage = LocalStorage(upload_dir)
    assert storage.materialize(str(legacy)) == legacy


class FakeMinio:
    instances: list["FakeMinio"] = []

    def __init__(self, endpoint, access_key, secret_key, secure):
        self.endpoint = endpoint
        self.objects: dict[tuple[str, str], bytes] = {}
        FakeMinio.instances.append(self)

    def bucket_exists(self, bucket):
        return True

    def make_bucket(self, bucket):
        return None

    def fput_object(self, bucket, key, path):
        self.objects[(bucket, key)] = Path(path).read_bytes()

    def fget_object(self, bucket, key, path):
        Path(path).write_bytes(self.objects[(bucket, key)])

    def remove_object(self, bucket, key):
        self.objects.pop((bucket, key), None)


def test_minio_storage_roundtrip(monkeypatch, tmp_path):
    import minio

    FakeMinio.instances.clear()
    monkeypatch.setattr(minio, "Minio", FakeMinio)
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        storage_driver="minio",
        minio_endpoint="127.0.0.1:9000",
        minio_access_key="key",
        minio_secret_key="secret",
    )
    storage = MinioStorage(settings)
    tmp_file = tmp_path / ".tmp.pdf"
    tmp_file.write_bytes(b"%PDF-1.4")

    ref = storage.save(tmp_file, "j_minio")
    assert ref == "minio:credit-reports/uploads/j_minio.pdf"
    assert not tmp_file.exists()
    assert storage.materialize(ref).read_bytes() == b"%PDF-1.4"
    assert storage.delete(ref) is True
    assert not (tmp_path / "cache" / "j_minio.pdf").exists()


def test_minio_requires_credentials(tmp_path):
    with pytest.raises(ValidationError) as exc:
        Settings(
            _env_file=None,
            data_dir=tmp_path,
            storage_driver="minio",
        )
    assert "MINIO_ENDPOINT" in str(exc.value)


def test_build_storage_defaults_to_local(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert build_storage(settings).name == "local"
