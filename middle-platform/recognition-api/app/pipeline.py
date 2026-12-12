"""任务处理流水线：解析 PDF → 扫描页 OCR → 落 pages 表 → 状态机流转。

后台执行，任何失败都落 `failed` + 错误码，不向调用方抛异常。
"""

import logging
import time

from . import db, jobs
from .config import Settings
from .embeddings import Embedder, get_embedder
from .errors import ApiError
from .extract import extract_and_store
from .indexing import index_job
from .llm import DeepSeekClient, LLMClient
from .ocr import (
    OCRProvider,
    build_review,
    get_provider,
    ocr_detailed,
    review_warning,
)
from .pages import StoredOCRLine, StoredPage, replace_ocr_lines, replace_pages
from .pdf import extract_pages, needs_ocr
from .reports import append_warnings, save_report, save_usage
from .retention import cleanup_expired
from .samples import maybe_save_sample
from .storage import StorageProvider, build_storage
from .rag_extract import extract_from_vector
from .units import index_report_units

logger = logging.getLogger(__name__)


def process_job(
    job_id: str,
    cfg: Settings,
    provider: OCRProvider | None = None,
    llm_client: LLMClient | None = None,
    embedder: Embedder | None = None,
    storage: StorageProvider | None = None,
) -> None:
    storage = storage or build_storage(cfg)
    with db.connect(cfg.resolved_db_path) as conn:
        job = jobs.get_job(conn, job_id)
        if job is None or job["status"] != "queued":
            return

        jobs.transition(conn, job_id, "processing", progress=10)
        conn.commit()
        started = _now()

        try:
            pdf_path = storage.materialize(job["stored_path"])
            pages = extract_pages(pdf_path)
            low_pages = [p.page for p in pages if needs_ocr(p, cfg.ocr_min_chars)]
            jobs.set_progress(conn, job_id, 30)
            conn.commit()
            # 有扫描页按扫描件 SLA，否则按电子件；每段外部调用后都检查一次
            sla_seconds = (
                cfg.sla_seconds_scanned if low_pages else cfg.sla_seconds_electronic
            )
            ocr_texts: dict[int, str] = {}
            ocr_lines: list[StoredOCRLine] = []
            review_notice: list[str] = []
            if low_pages:
                ocr = provider or get_provider(cfg)
                ocr_pages = ocr_detailed(ocr, pdf_path, low_pages)
                ocr_texts = {
                    number: page.text for number, page in ocr_pages.items()
                }
                ocr_lines = [
                    StoredOCRLine(
                        page=line.page,
                        line_no=line.line_no,
                        text=line.text,
                        confidence=line.confidence,
                        left=line.left,
                        top=line.top,
                        width=line.width,
                        height=line.height,
                    )
                    for page in ocr_pages.values()
                    for line in page.lines
                ]
                # 低置信度行不能只标红：要汇总成一条识别提示，让人知道哪些行需要复核
                notice = review_warning(build_review(ocr_lines))
                if notice:
                    review_notice.append(notice)
                _ensure_within_deadline(started, sla_seconds)
                jobs.set_progress(conn, job_id, 50)
                conn.commit()

            stored = [
                StoredPage(
                    page=p.page,
                    text=ocr_texts.get(p.page, p.text),
                    source="ocr" if p.page in ocr_texts else "text",
                    bbox=p.bbox,
                )
                for p in pages
            ]
            replace_pages(conn, job_id, stored)
            replace_ocr_lines(conn, job_id, ocr_lines)
            jobs.set_progress(conn, job_id, 60)
            # 先提交再调模型：否则长耗时调用期间一直持有写锁，状态查询会 database is locked
            conn.commit()

            embedder = embedder or get_embedder(cfg)
            indexed = index_job(conn, job_id, stored, cfg, embedder)
            jobs.set_progress(conn, job_id, 70)
            conn.commit()
            _ensure_within_deadline(started, sla_seconds)

            client = llm_client
            if client is None and cfg.deepseek_api_key is not None:
                client = DeepSeekClient(
                    cfg.deepseek_api_key.get_secret_value(),
                    cfg.deepseek_base_url,
                    cfg.model,
                )
            if client is not None:
                try:
                    report = None
                    if cfg.retrieval_extract and indexed:
                        try:
                            report, fields, warnings = extract_from_vector(
                                conn, job_id, len(stored), cfg, embedder, client
                            )
                            save_report(
                                conn,
                                job_id,
                                schema_version=str(
                                    report["report_meta"].get("schema_version") or "2.0"
                                ),
                                report=report,
                                sections=[],
                                fields=fields,
                                warnings=warnings,
                                mode="rag",
                            )
                        except ApiError as exc:
                            logger.warning(
                                "任务 %s 向量库抽取失败，回退全文：%s", job_id, exc
                            )
                    if report is None:
                        report, fields, warnings = extract_and_store(
                            conn, job_id, stored, client, cfg.llm_token_budget
                        )
                    _ensure_within_deadline(started, sla_seconds)
                    try:
                        index_report_units(conn, job_id, report, cfg, embedder)
                    except Exception:
                        logger.exception("结构化单元入库失败 job=%s", job_id)
                    try:
                        maybe_save_sample(
                            conn, job_id, stored, fields, warnings, cfg, embedder
                        )
                    except Exception:
                        logger.exception("保存提取样本失败 job=%s", job_id)
                finally:
                    _record_usage(conn, job_id, client)
            else:
                logger.info("任务 %s 未配置模型密钥，只做解析，不做字段抽取", job_id)

            # 低置信度行提示补进已保存的识别提示，结果页与导出 PDF 都能看到
            append_warnings(conn, job_id, review_notice)
            jobs.set_progress(conn, job_id, 90)
            jobs.transition(conn, job_id, "succeeded", progress=100)
            conn.commit()
            logger.info(
                "任务完成 job=%s 页数=%d OCR页=%d", job_id, len(stored), len(ocr_texts)
            )
        except ApiError as exc:
            _fail(conn, job_id, exc.code, exc.message)
        except Exception:
            logger.exception("任务处理异常 job=%s", job_id)
            _fail(conn, job_id, "FILE_CORRUPT", "PDF 处理失败")

        _cleanup(conn, cfg)


def _now() -> float:
    """抽出时间源，测试可直接替换，避免 patch 全局 time 模块。"""
    return time.monotonic()


def _ensure_within_deadline(started: float, sla_seconds: int) -> None:
    """超过 SLA 立即失败，不再继续消耗 OCR/模型调用。"""
    if _now() - started > sla_seconds:
        raise ApiError("TASK_TIMEOUT", f"处理超过 {sla_seconds} 秒未完成")


def _record_usage(conn, job_id: str, client: LLMClient) -> None:
    usage = getattr(client, "usage_totals", None) or getattr(client, "last_usage", None)
    if not usage:
        return
    try:
        save_usage(conn, job_id, usage)
        conn.commit()
    except Exception:
        logger.exception("记录模型 usage 失败 job=%s", job_id)


def _cleanup(conn, cfg: Settings) -> None:
    try:
        stats = cleanup_expired(conn, cfg)
        if stats["pdf_deleted"] or stats["jobs_deleted"]:
            logger.info("留存清理：%s", stats)
    except Exception:
        logger.exception("留存清理失败")


def _fail(conn, job_id: str, code: str, message: str) -> None:
    logger.warning("任务失败 job=%s code=%s message=%s", job_id, code, message)
    jobs.transition(
        conn, job_id, "failed", error_code=code, error_message=message
    )
    conn.commit()
