"""对象存储适配层：本地目录 / MinIO（S3 协议）。

引用格式：
- `local:/abs/path.pdf`
- `minio:bucket/uploads/j_xxx.pdf`

旧库里的绝对路径仍按本地文件兼容读取。
"""

import logging
import os
from pathlib import Path
from typing import Protocol

from .config import Settings
from .errors import ApiError

logger = logging.getLogger(__name__)


class StorageProvider(Protocol):
    name: str

    def save(self, tmp_path: Path, job_id: str) -> str: ...

    def materialize(self, reference: str | None) -> Path: ...

    def delete(self, reference: str | None) -> bool: ...


class LocalStorage:
    name = "local"

    def __init__(self, upload_dir: Path) -> None:
        self._upload_dir = upload_dir

    def save(self, tmp_path: Path, job_id: str) -> str:
        final_path = self._upload_dir / f"{job_id}.pdf"
        os.replace(tmp_path, final_path)
        return f"local:{final_path}"

    def materialize(self, reference: str | None) -> Path:
        if not reference:
            raise ApiError("FILE_MISSING", "原始文件不存在")
        path = Path(reference[6:]) if reference.startswith("local:") else Path(reference)
        if not path.exists():
            raise ApiError("FILE_MISSING", "原始文件不存在或已过留存期")
        return path

    def delete(self, reference: str | None) -> bool:
        if not reference:
            return False
        path = Path(reference[6:]) if reference.startswith("local:") else Path(reference)
        try:
            path.resolve().relative_to(self._upload_dir.resolve())
        except ValueError:
            logger.warning("留存清理：路径不在上传目录内，跳过 %s", reference)
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            logger.warning("留存清理：删除文件失败 %s（%s）", reference, exc)
            return False


class MinioStorage:
    name = "minio"

    def __init__(self, settings: Settings) -> None:
        try:
            from minio import Minio
        except ImportError as exc:  # pragma: no cover - 仅在未安装依赖时触发
            raise RuntimeError(
                "STORAGE_DRIVER=minio 需要安装 minio 包：pip install minio"
            ) from exc

        if not settings.minio_endpoint or not settings.minio_access_key or not settings.minio_secret_key:
            raise RuntimeError(
                "STORAGE_DRIVER=minio 需要配置 MINIO_ENDPOINT / MINIO_ACCESS_KEY / MINIO_SECRET_KEY"
            )
        access_key = settings.minio_access_key.get_secret_value()
        secret_key = settings.minio_secret_key.get_secret_value()
        self._client = Minio(
            settings.minio_endpoint,
            access_key=access_key,
            secret_key=secret_key,
            secure=settings.minio_secure,
        )
        self._bucket = settings.minio_bucket
        self._cache_dir = settings.data_dir / "cache"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            if not self._client.bucket_exists(self._bucket):
                self._client.make_bucket(self._bucket)
        except Exception as exc:
            raise RuntimeError(f"MinIO 不可用或桶创建失败：{exc}") from exc

    def save(self, tmp_path: Path, job_id: str) -> str:
        key = f"uploads/{job_id}.pdf"
        try:
            self._client.fput_object(self._bucket, key, str(tmp_path))
        except Exception as exc:
            raise ApiError("STORAGE_FAILED", "原始文件写入对象存储失败") from exc
        finally:
            tmp_path.unlink(missing_ok=True)
        return f"minio:{self._bucket}/{key}"

    def materialize(self, reference: str | None) -> Path:
        if not reference:
            raise ApiError("FILE_MISSING", "原始文件不存在")
        if not reference.startswith("minio:"):
            # 兼容切换到 MinIO 前遗留的本地文件
            legacy = Path(reference)
            if legacy.exists():
                return legacy
            raise ApiError("FILE_MISSING", "原始文件不存在或已过留存期")
        bucket_key = reference[6:]
        bucket, _, key = bucket_key.partition("/")
        if not bucket or not key:
            raise ApiError("FILE_MISSING", "对象存储引用不合法")
        cache_path = self._cache_dir / Path(key).name
        if not cache_path.exists():
            try:
                self._client.fget_object(bucket, key, str(cache_path))
            except Exception as exc:
                raise ApiError("FILE_MISSING", "原始文件不存在或已过留存期") from exc
        return cache_path

    def delete(self, reference: str | None) -> bool:
        if not reference:
            return False
        if not reference.startswith("minio:"):
            try:
                Path(reference).unlink()
                return True
            except FileNotFoundError:
                return False
            except OSError:
                return False
        bucket_key = reference[6:]
        bucket, _, key = bucket_key.partition("/")
        if not bucket or not key:
            return False
        removed = False
        try:
            self._client.remove_object(bucket, key)
            removed = True
        except Exception as exc:
            logger.warning("留存清理：删除对象失败 %s（%s）", reference, exc)
        try:
            (self._cache_dir / Path(key).name).unlink(missing_ok=True)
        except OSError:
            pass
        return removed


def build_storage(settings: Settings) -> StorageProvider:
    if settings.storage_driver == "minio":
        return MinioStorage(settings)
    settings.ensure_dirs()
    return LocalStorage(settings.upload_dir)
