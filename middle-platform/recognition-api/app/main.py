"""recognition-api 入口。

第 1 张任务卡只提供骨架：配置加载、日志脱敏、SQLite 初始化、GET /health。
上传、解析、抽取、检索等能力在后续任务卡里加到各自的路由模块。
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .db import check_db, connect, init_db
from .embeddings import Embedder
from .errors import ApiError, api_error_handler
from .llm import LLMClient
from .logging_setup import setup_logging
from .ocr import OCRProvider
from .retention import cleanup_expired
from .routes.jobs import router as jobs_router
from .routes.reports import router as reports_router
from .routes.search import router as search_router
from .storage import StorageProvider, build_storage

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    ocr_provider: OCRProvider | None = None,
    llm_client: LLMClient | None = None,
    embedder: Embedder | None = None,
    storage: StorageProvider | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    storage = storage or build_storage(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging(
            log_file=cfg.log_dir / "recognition.log",
            max_bytes=cfg.log_max_bytes,
            backup_count=cfg.log_backup_count,
        )
        cfg.ensure_dirs()
        init_db(cfg.resolved_db_path)
        try:
            with connect(cfg.resolved_db_path) as conn:
                stats = cleanup_expired(conn, cfg, storage=storage)
            if stats["pdf_deleted"] or stats["jobs_deleted"]:
                logger.info("启动留存清理：%s", stats)
        except Exception:
            logger.exception("启动留存清理失败")
        logger.info(
            "启动 %s v%s，数据边界=%s，存储=%s，数据库=%s",
            cfg.service_name,
            cfg.version,
            cfg.data_boundary,
            storage.name,
            cfg.resolved_db_path,
        )
        yield
        logger.info("停止 %s", cfg.service_name)

    app = FastAPI(title=cfg.service_name, version=cfg.version, lifespan=lifespan)
    app.state.settings = cfg
    app.state.ocr_provider = ocr_provider
    app.state.llm_client = llm_client
    app.state.embedder = embedder
    app.state.storage = storage
    app.add_exception_handler(ApiError, api_error_handler)
    app.include_router(jobs_router)
    app.include_router(reports_router)
    app.include_router(search_router)

    @app.get("/health")
    def health() -> JSONResponse:
        try:
            check_db(cfg.resolved_db_path)
            db_status = "ok"
        except Exception:
            logger.exception("健康检查：数据库不可用")
            db_status = "error"

        body = {
            "status": "ok" if db_status == "ok" else "degraded",
            "service": cfg.service_name,
            "version": cfg.version,
            "database": db_status,
            "data_boundary": cfg.data_boundary,
            "vector_store": cfg.vector_store,
            "ocr_provider": cfg.ocr_provider,
            "storage_driver": storage.name,
        }
        return JSONResponse(body, status_code=200 if db_status == "ok" else 503)

    return app


app = create_app()
