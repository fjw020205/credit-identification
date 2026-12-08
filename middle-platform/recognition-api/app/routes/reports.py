"""结构化结果查询。"""

import json

from fastapi import APIRouter, Depends, Request

from .. import db, jobs, reports
from ..deps import require_user
from ..errors import ApiError
from ..logging_setup import mask_text
from ..pages import list_pages

router = APIRouter(prefix="/v1/reports", tags=["reports"])


def _owned_job(conn, job_id: str, user_id: str) -> None:
    job = jobs.get_job(conn, job_id)
    # 他人任务、未成功、无结果统一 404，不暴露任务是否存在
    if job is None or job["user_id"] != user_id or job["status"] != "succeeded":
        raise ApiError("NOT_FOUND", "结果不存在")


@router.get("/{job_id}")
def get_report(
    job_id: str, request: Request, user_id: str = Depends(require_user)
) -> dict:
    cfg = request.app.state.settings
    with db.connect(cfg.resolved_db_path) as conn:
        _owned_job(conn, job_id, user_id)
        row = reports.get_report(conn, job_id)
        if row is None:
            raise ApiError("NOT_FOUND", "结果不存在")

        fields = {}
        for item in reports.list_fields(conn, job_id):
            key = item.pop("field_key")
            fields[key] = item
        summary = json.loads(row["summary"] or "{}")
        jobs.add_audit(
            conn,
            job_id=job_id,
            actor=user_id,
            action="view_result",
            ip=request.client.host if request.client else None,
        )
        return {
            "job_id": job_id,
            "status": "succeeded",
            "schema_version": row["schema_version"],
            "fields": fields,
            "sections": summary.get("sections", []),
            "warnings": summary.get("warnings", []),
            "report": summary.get("report"),
            "mode": summary.get("mode"),
            "usage": reports.get_usage(conn, job_id),
        }


@router.get("/{job_id}/blocks")
def get_report_blocks(
    job_id: str, request: Request, user_id: str = Depends(require_user)
) -> dict:
    """原文块视图：逐页逐行返回，供前端按需展开；文本已脱敏。"""
    cfg = request.app.state.settings
    with db.connect(cfg.resolved_db_path) as conn:
        _owned_job(conn, job_id, user_id)
        blocks = [
            {"page": row["page"], "words": mask_text(line.strip()), "source": row["source"]}
            for row in list_pages(conn, job_id)
            for line in row["text"].splitlines()
            if line.strip()
        ]
        return {"job_id": job_id, "count": len(blocks), "blocks": blocks}
