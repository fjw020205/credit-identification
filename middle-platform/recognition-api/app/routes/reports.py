"""结构化结果查询。"""

import json

from fastapi import APIRouter, Depends, Request, Response

from .. import db, jobs, reports
from ..deps import require_user
from ..errors import ApiError
from ..logging_setup import mask_text
from ..pages import list_ocr_lines, list_pages
from ..ocr import review_line

from ..risk import build_risk, export_pdf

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
        meta = (summary.get("report") or {}).get("report_meta") or {}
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
            # 截断/漏页单独透出，前端不必去 report_meta 里翻
            "pages_truncated": meta.get("pages_truncated") or [],
            "missing_pages": meta.get("missing_pages") or [],
            "report": summary.get("report"),
            "mode": summary.get("mode"),
            "risk": build_risk(fields),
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
        ocr_lines = []
        review_count = 0
        for row in list_ocr_lines(conn, job_id):
            review = review_line(
                row["page"], row["line_no"], row["text"], row["confidence"]
            )
            if review is not None:
                review_count += 1
            ocr_lines.append(
                {
                    "page": row["page"],
                    "line": row["line_no"],
                    "text": mask_text(row["text"]),
                    "confidence": row["confidence"],
                    "box": {
                        "left": row["left"],
                        "top": row["top"],
                        "width": row["width"],
                        "height": row["height"],
                    },
                    # 低置信度行给出复核标记与建议值；建议值同样打码后再外发
                    "needs_review": review is not None,
                    "suggested_text": mask_text(review.suggested_text)
                    if review and review.suggested_text
                    else None,
                    "review_reason": review.reason if review else None,
                }
            )
        return {
            "job_id": job_id,
            "count": len(blocks),
            "blocks": blocks,
            "ocr_line_count": len(ocr_lines),
            "ocr_lines": ocr_lines,
            "review_count": review_count,
        }


@router.get("/{job_id}/export.pdf")
def export_report(
    job_id: str, request: Request, user_id: str = Depends(require_user)
) -> Response:
    """导出不含原文的结果 PDF。"""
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
        audit_id = jobs.add_audit(
            conn,
            job_id=job_id,
            actor=user_id,
            action="export_pdf",
            ip=request.client.host if request.client else None,
        )
        pdf = export_pdf(
            job_id,
            fields,
            build_risk(fields),
            report=summary.get("report"),
            warnings=summary.get("warnings"),
            serial=f"A{audit_id}",
        )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="credit-{job_id}.pdf"'
        },
    )


@router.delete("/{job_id}", status_code=204)
def delete_report(
    job_id: str, request: Request, user_id: str = Depends(require_user)
) -> Response:
    """删除本人报告：原文、结果、索引、关联样本，审计保留。"""
    cfg = request.app.state.settings
    with db.connect(cfg.resolved_db_path) as conn:
        job = jobs.get_job(conn, job_id)
        # 他人任务与不存在统一 404，不暴露是否存在
        if job is None or job["user_id"] != user_id:
            raise ApiError("NOT_FOUND", "任务不存在")
        if job["status"] in jobs.ACTIVE_STATUSES:
            raise ApiError("TASK_IN_PROGRESS", "任务处理中，暂不能删除")

        request.app.state.storage.delete(job["stored_path"])
        try:
            (cfg.index_dir / f"{job_id}.faiss").unlink(missing_ok=True)
        except OSError:
            pass
        conn.execute("DELETE FROM extract_samples WHERE job_id = ?", (job_id,))
        jobs.add_audit(
            conn,
            job_id=job_id,
            actor=user_id,
            action="delete_report",
            ip=request.client.host if request.client else None,
        )
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    return Response(status_code=204)
