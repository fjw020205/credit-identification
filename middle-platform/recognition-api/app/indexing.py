"""报告文本块索引：写 chunks 表，并为当前任务建 FAISS 索引。

向量模型不可用时只保留 chunks（BM25 可用），不影响任务成功。
"""

import logging

from .chunks import list_chunks, replace_chunks, update_embedding_ids
from .config import Settings
from .embeddings import Embedder, EmbeddingUnavailable
from .pages import StoredPage
from .sections import split_chunks
from .vector_store import FaissIndex

logger = logging.getLogger(__name__)


def index_job(
    conn,
    job_id: str,
    pages: list[StoredPage],
    cfg: Settings,
    embedder: Embedder | None,
) -> bool:
    """返回是否成功建立向量索引；chunks 无论如何都会落库。"""
    pairs = replace_chunks(conn, job_id, split_chunks(pages))
    conn.commit()
    if not pairs or embedder is None:
        return False

    texts = [block.text for _, block in pairs]
    try:
        vectors = embedder.embed(texts)
    except EmbeddingUnavailable as exc:
        logger.warning("任务 %s 向量化降级为 BM25：%s", job_id, exc)
        return False
    except Exception:
        logger.exception("任务 %s 向量化异常，降级为 BM25", job_id)
        return False

    if len(vectors) != len(pairs):
        logger.warning("任务 %s 向量数量与文本块不一致，跳过索引", job_id)
        return False

    index = FaissIndex(cfg.index_dir / f"{job_id}.faiss")
    index.reset()
    ids = [chunk_id for chunk_id, _ in pairs]
    try:
        index.add(ids, vectors)
        index.save()
    except Exception:
        logger.exception("任务 %s FAISS 建索引失败，降级为 BM25", job_id)
        return False

    update_embedding_ids(conn, ids)
    conn.commit()
    return True


def rebuild_job_index(conn, job_id: str, cfg: Settings, embedder: Embedder) -> bool:
    """按当前 chunks 全量重建索引；结构化单元入库后调用。"""
    rows = list_chunks(conn, job_id)
    if not rows:
        return False
    texts = [row["text"] for row in rows]
    try:
        vectors = embedder.embed(texts)
    except EmbeddingUnavailable as exc:
        logger.warning("任务 %s 重建索引降级为 BM25：%s", job_id, exc)
        return False
    except Exception:
        logger.exception("任务 %s 重建索引异常，降级为 BM25", job_id)
        return False
    if len(vectors) != len(rows):
        logger.warning("任务 %s 向量数量与文本块不一致，跳过重建", job_id)
        return False

    ids = [row["id"] for row in rows]
    index = FaissIndex(cfg.index_dir / f"{job_id}.faiss")
    index.reset()
    try:
        index.add(ids, vectors)
        index.save()
    except Exception:
        logger.exception("任务 %s 重建 FAISS 索引失败，降级为 BM25", job_id)
        return False
    update_embedding_ids(conn, ids)
    conn.commit()
    return True
