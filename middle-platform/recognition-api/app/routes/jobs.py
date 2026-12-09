"""上传与任务查询接口。"""

import hashlib
import os
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Request, UploadFile

from .. import db, jobs
from ..deps import require_user
from ..errors import ApiError
from ..pdf import inspect_pdf
from ..pipeline import process_job

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])

_CHUNK = 1024 * 1024


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("", status_code=202)
async def create_job(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user_id: str = Depends(require_user),
) -> dict:
    cfg = request.app.state.settings
    filename = file.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise ApiError("FILE_TYPE_INVALID", "只接受 PDF 文件")

    cfg.ensure_dirs()
    tmp_path = cfg.upload_dir / f".tmp-{uuid4().hex}.pdf"
    digest = hashlib.sha256()
    size = 0
    final_path = None
    try:
        with open(tmp_path, "wb") as out:
            while True:
                chunk = await file.read(_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > cfg.pdf_max_mb * 1024 * 1024:
                    raise ApiError("FILE_TOO_LARGE", f"文件超过 {cfg.pdf_max_mb}MB")
                digest.update(chunk)
                out.write(chunk)

        if size == 0:
            raise ApiError("FILE_TYPE_INVALID", "文件为空")
        with open(tmp_path, "rb") as fh:
            if fh.read(5) != b"%PDF-":
                raise ApiError("FILE_TYPE_INVALID", "文件不是 PDF")

        page_count = inspect_pdf(tmp_path)
        if page_count > cfg.pdf_max_pages:
            raise ApiError(
                "PAGE_LIMIT_EXCEEDED", f"页数超过 {cfg.pdf_max_pages} 页"
            )

        file_hash = digest.hexdigest()
        with db.connect(cfg.resolved_db_path) as conn:
            existing = jobs.find_by_hash(conn, user_id, file_hash)
            # 已成功/处理中的同文件直接复用；失败任务允许用同一文件重试
            if existing is not None and existing["status"] != "failed":
                return {"job_id": existing["id"], "status": existing["status"]}
            if jobs.user_has_active_job(conn, user_id):
                raise ApiError("TASK_IN_PROGRESS", "已有处理中的任务，请稍后再试")

            if existing is not None:
                job_id = existing["id"]
                final_path = cfg.upload_dir / f"{job_id}.pdf"
                os.replace(tmp_path, final_path)
                jobs.clear_job_artifacts(conn, job_id)
                jobs.reset_for_retry(
                    conn,
                    job_id,
                    original_name=filename,
                    page_count=page_count,
                    stored_path=str(final_path),
                )
                try:
                    (cfg.index_dir / f"{job_id}.faiss").unlink(missing_ok=True)
                except OSError:
                    pass
                jobs.add_audit(
                    conn,
                    job_id=job_id,
                    actor=user_id,
                    action="retry_upload",
                    ip=_client_ip(request),
                )
                conn.commit()
                background_tasks.add_task(
                    process_job,
                    job_id,
                    cfg,
                    request.app.state.ocr_provider,
                    request.app.state.llm_client,
                    request.app.state.embedder,
                )
                return {"job_id": job_id, "status": "queued", "retried": True}

            job_id = jobs.new_job_id()
            final_path = cfg.upload_dir / f"{job_id}.pdf"
            os.replace(tmp_path, final_path)
            jobs.insert_job(
                conn,
                job_id=job_id,
                user_id=user_id,
                file_hash=file_hash,
                original_name=filename,
                page_count=page_count,
                stored_path=str(final_path),
            )
            jobs.add_audit(
                conn,
                job_id=job_id,
                actor=user_id,
                action="upload",
                ip=_client_ip(request),
            )
        background_tasks.add_task(
            process_job,
            job_id,
            cfg,
            request.app.state.ocr_provider,
            request.app.state.llm_client,
            request.app.state.embedder,
        )
        return {"job_id": job_id, "status": "queued"}
    except Exception:
        if final_path is not None and final_path.exists():
            final_path.unlink()
        raise
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                # 提交失败时清理失败不覆盖原始错误
                pass


@router.get("/{job_id}")
def get_job(
    job_id: str,
    request: Request,
    user_id: str = Depends(require_user),
) -> dict:
    cfg = request.app.state.settings
    with db.connect(cfg.resolved_db_path) as conn:
        row = jobs.get_job(conn, job_id)
        # 不是本人任务也返回 404，不暴露任务是否存在
        if row is None or row["user_id"] != user_id:
            raise ApiError("NOT_FOUND", "任务不存在")
        jobs.add_audit(
            conn,
            job_id=job_id,
            actor=user_id,
            action="view_status",
            ip=_client_ip(request),
        )
        return {
            "job_id": row["id"],
            "status": row["status"],
            "progress": row["progress"],
            "error_code": row["error_code"],
            "error_message": row["error_message"],
            "page_count": row["page_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
