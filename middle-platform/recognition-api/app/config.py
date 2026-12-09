"""配置加载与校验。

所有配置只来自环境变量或 .env 文件，不在代码里硬编码。
密钥使用 SecretStr，避免被 print / repr / 日志意外带出。
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
# 中台共享数据目录：上传文件、SQLite、FAISS 索引都放在这里，已 gitignore
DEFAULT_DATA_DIR = BASE_DIR.parent / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "recognition-api"
    version: str = "0.1.0"

    # 数据边界 / 向量库 / 模型：只允许规格里列出的取值
    data_boundary: Literal["hybrid", "cloud", "local"] = "hybrid"
    vector_store: Literal["faiss", "chroma", "qdrant", "milvus", "pgvector"] = "faiss"
    model: str = "deepseek-flash"
    embedding_model: str = "BAAI/bge-m3"

    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    # OCR：baidu（云端，需授权）/ local（RapidOCR 本地）
    ocr_provider: Literal["baidu", "local"] = "baidu"
    # 单页可抽取文本少于该字符数时视为扫描页，送 OCR
    ocr_min_chars: int = Field(default=30, ge=1, le=1000)
    baidu_ocr_api_key: SecretStr | None = None
    baidu_ocr_secret_key: SecretStr | None = None
    # 壳调用中台时校验；为空表示本地开发不校验（身份仍由 X-User-Id 提供）
    api_key: SecretStr | None = None

    # 上传与处理边界
    pdf_max_mb: int = Field(default=20, ge=1, le=200)
    pdf_max_pages: int = Field(default=100, ge=1, le=1000)
    max_concurrency: int = Field(default=5, ge=1, le=50)
    sla_seconds_electronic: int = Field(default=90, ge=10)
    sla_seconds_scanned: int = Field(default=180, ge=10)
    # 单份报告模型消耗上限；Schema 2.2 全量明细约 2.4 万 token，超出只告警、不丢弃结果
    llm_token_budget: int = Field(default=40000, ge=100)
    # 抽取方式：True=先从向量库检索片段再抽取；False=整份原文直送
    retrieval_extract: bool = True

    # 留存
    retention_pdf_hours: int = Field(default=24, ge=1)
    retention_result_days: int = Field(default=30, ge=1)

    # 对象存储：local（默认）/ minio（S3 协议，本地或自建）
    storage_driver: Literal["local", "minio"] = "local"
    minio_endpoint: str | None = None
    minio_access_key: SecretStr | None = None
    minio_secret_key: SecretStr | None = None
    minio_bucket: str = "credit-reports"
    minio_secure: bool = False

    data_dir: Path = DEFAULT_DATA_DIR
    db_path: Path | None = None
    # 运行日志落盘与轮转：单文件上限与保留份数
    log_max_bytes: int = Field(default=5 * 1024 * 1024, ge=64 * 1024)
    log_backup_count: int = Field(default=5, ge=1, le=50)

    @field_validator("model")
    @classmethod
    def _reject_pro_model(cls, value: str) -> str:
        if "pro" in value.lower():
            raise ValueError("模型只能是 flash 版本，禁止使用 deepseek-v4-pro")
        return value

    @model_validator(mode="after")
    def _minio_requires_credentials(self) -> "Settings":
        if self.storage_driver == "minio":
            missing = [
                name
                for name, value in (
                    ("MINIO_ENDPOINT", self.minio_endpoint),
                    ("MINIO_ACCESS_KEY", self.minio_access_key),
                    ("MINIO_SECRET_KEY", self.minio_secret_key),
                )
                if not value
            ]
            if missing:
                raise ValueError(
                    "STORAGE_DRIVER=minio 时必须配置：" + "、".join(missing)
                )
            if not self.minio_bucket.strip():
                raise ValueError("MINIO_BUCKET 不能为空")
        return self

    @model_validator(mode="after")
    def _local_boundary_forbids_cloud_ocr(self) -> "Settings":
        if self.data_boundary == "local" and self.ocr_provider == "baidu":
            raise ValueError(
                "DATA_BOUNDARY=local 时 OCR_PROVIDER 必须为 local，"
                "禁止把报告原文发往百度 OCR"
            )
        return self

    @property
    def resolved_db_path(self) -> Path:
        return self.db_path or (self.data_dir / "recognition.db")

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.index_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "cache").mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    """进程级单例。配置非法时 pydantic 会抛出带字段名的 ValidationError。"""
    return Settings()
