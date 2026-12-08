"""报告检索接口。"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import db, jobs
from ..deps import require_user
from ..embeddings import get_embedder
from ..errors import ApiError
from ..samples import search_samples
from ..search import search_job

router = APIRouter(prefix="/v1/search", tags=["search"])


class SearchRequest(BaseModel):
    job_id: str
    query: str = Field(min_length=1, max_length=200)
    top_k: int = Field(default=5, ge=1, le=20)


class SampleSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    top_k: int = Field(default=3, ge=1, le=10)


@router.post("")
def search(
    payload: SearchRequest,
    request: Request,
    user_id: str = Depends(require_user),
) -> dict:
    cfg = request.app.state.settings
    with db.connect(cfg.resolved_db_path) as conn:
        job = jobs.get_job(conn, payload.job_id)
        if job is None or job["user_id"] != user_id:
            raise ApiError("NOT_FOUND", "任务不存在")

        embedder = request.app.state.embedder or get_embedder(cfg)
        results, vector_used = search_job(
            conn, payload.job_id, payload.query, payload.top_k, cfg, embedder
        )
        jobs.add_audit(
            conn,
            job_id=payload.job_id,
            actor=user_id,
            action="search",
            ip=request.client.host if request.client else None,
        )
        return {
            "results": results,
            "vector_used": vector_used,
            "message": None if results else "未找到",
        }


@router.post("/samples")
def search_sample_library(
    payload: SampleSearchRequest,
    request: Request,
    user_id: str = Depends(require_user),
) -> dict:
    """检索脱敏的成功提取样本，只作参考，不覆盖当前抽取结果。"""
    cfg = request.app.state.settings
    with db.connect(cfg.resolved_db_path) as conn:
        embedder = request.app.state.embedder or get_embedder(cfg)
        results = search_samples(
            conn, payload.query, payload.top_k, cfg, embedder
        )
        jobs.add_audit(
            conn,
            job_id=None,
            actor=user_id,
            action="search_samples",
            ip=request.client.host if request.client else None,
        )
        return {"results": results, "message": None if results else "未找到"}
