"""报告检索：BM25 + FAISS 混合；向量不可用时自动降级 BM25。"""

import logging

from .bm25 import score_texts
from .chunks import list_chunks
from .config import Settings
from .embeddings import Embedder, EmbeddingUnavailable
from .logging_setup import mask_text
from .pages import list_pages
from .vector_store import FaissIndex

logger = logging.getLogger(__name__)


def search_job(
    conn,
    job_id: str,
    query: str,
    top_k: int,
    cfg: Settings,
    embedder: Embedder | None,
    mask: bool = True,
) -> tuple[list[dict], bool]:
    rows = list_chunks(conn, job_id)
    if not rows:
        return [], False

    texts = [row["text"] for row in rows]
    page_texts = {row["page"]: row["text"] for row in list_pages(conn, job_id)}
    bm25_scores = score_texts(query, texts)
    max_bm25 = max(bm25_scores) if bm25_scores else 0.0
    combined = {
        index: (0.4 * bm25_scores[index] / max_bm25 if max_bm25 else 0.0)
        for index in range(len(rows))
    }

    vector_used = False
    if embedder is not None:
        index = FaissIndex(cfg.index_dir / f"{job_id}.faiss")
        if index.exists:
            vector = None
            try:
                vector = embedder.embed([query])[0]
            except EmbeddingUnavailable as exc:
                logger.warning("检索向量化不可用，降级 BM25：%s", exc)
            except Exception:
                logger.exception("检索向量化异常，降级 BM25")
            if vector:
                id_to_position = {row["id"]: position for position, row in enumerate(rows)}
                for chunk_id, score in index.search(vector, max(top_k * 5, 10)):
                    position = id_to_position.get(chunk_id)
                    if position is not None:
                        combined[position] += 0.6 * max(0.0, score)
                        vector_used = True

    order = [
        index
        for index in sorted(combined, key=combined.get, reverse=True)
        if combined[index] > 0
    ][:top_k]
    results = [
        {
            "page": rows[index]["page"],
            "section": rows[index]["section"],
            "text": mask_text(rows[index]["text"]) if mask else rows[index]["text"],
            # 原文子块：父块是整页文本；结构化单元本身已是完整事实，父块即自身
            "parent_text": (
                mask_text(
                    rows[index]["text"]
                    if rows[index]["section"].startswith("结构化:")
                    else page_texts.get(rows[index]["page"], "")
                )
                if mask
                else (
                    rows[index]["text"]
                    if rows[index]["section"].startswith("结构化:")
                    else page_texts.get(rows[index]["page"], "")
                )
            ),
            "score": round(combined[index], 4),
            "source": "hybrid" if vector_used else "bm25",
        }
        for index in order
    ]
    return results, vector_used
