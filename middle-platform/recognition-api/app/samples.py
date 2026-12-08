"""成功提取样本库：只收脱敏且全部核心字段校验通过的样本。

样本用于后续 few-shot 参考，不覆盖当前抽取结果。
"""

import json
import logging

from .bm25 import score_texts
from .config import Settings
from .embeddings import Embedder, EmbeddingUnavailable
from .jobs import now_iso
from .logging_setup import mask_text
from .pages import StoredPage
from .vector_store import FaissIndex

logger = logging.getLogger(__name__)


def _mask_name(name: str | None) -> str | None:
    if not name:
        return name
    text = str(name)
    return text[0] + "*" * (len(text) - 1)


def _mask_sample_text(text: str, name: str | None) -> str:
    masked = mask_text(text)
    if name:
        masked = masked.replace(str(name), _mask_name(name) or "")
    return masked


def _mask_fields(fields: dict, name: str | None) -> dict:
    payload = {}
    for key, item in fields.items():
        entry = dict(item)
        if entry.get("value") is not None:
            entry["value"] = _mask_sample_text(str(entry["value"]), name)
        if entry.get("raw") is not None:
            entry["raw"] = _mask_sample_text(str(entry["raw"]), name)
        payload[key] = entry
    return payload


def maybe_save_sample(
    conn,
    job_id: str,
    pages: list[StoredPage],
    fields: dict,
    warnings: list[str],
    cfg: Settings,
    embedder: Embedder | None,
) -> int | None:
    if warnings:
        return None
    if any(item.get("status") != "ok" for item in fields.values()):
        return None

    name = fields.get("name", {}).get("value")
    text = "\n".join(page.text for page in pages)
    clean_text = _mask_sample_text(text[:2000], name)
    raw_snippet = _mask_sample_text(text[:300], name)
    fields_json = json.dumps(_mask_fields(fields, name), ensure_ascii=False)

    existing = conn.execute(
        "SELECT 1 FROM extract_samples WHERE job_id = ? AND fields_json = ?",
        (job_id, fields_json),
    ).fetchone()
    if existing:
        return None

    confidence = round(
        sum(float(item.get("confidence") or 0) for item in fields.values())
        / max(1, len(fields)),
        4,
    )
    cursor = conn.execute(
        "INSERT INTO extract_samples (job_id, raw_snippet, clean_text, fields_json, "
        "confidence, validated_by, embedding_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, 'rule', NULL, ?)",
        (job_id, raw_snippet, clean_text, fields_json, confidence, now_iso()),
    )
    sample_id = int(cursor.lastrowid)
    conn.commit()

    if embedder is not None:
        try:
            vector = embedder.embed([clean_text])[0]
            index = FaissIndex(cfg.index_dir / "samples.faiss")
            index.add([sample_id], [vector])
            index.save()
            conn.execute(
                "UPDATE extract_samples SET embedding_id = ? WHERE id = ?",
                (sample_id, sample_id),
            )
            conn.commit()
        except EmbeddingUnavailable as exc:
            logger.warning("样本未入 FAISS，仅存 SQLite：%s", exc)
        except Exception:
            logger.exception("样本写入 FAISS 失败，仅存 SQLite")

    return sample_id


def search_samples(
    conn,
    query: str,
    top_k: int,
    cfg: Settings,
    embedder: Embedder | None,
) -> list[dict]:
    rows = conn.execute(
        "SELECT id, clean_text, fields_json, confidence FROM extract_samples ORDER BY id"
    ).fetchall()
    if not rows:
        return []

    texts = [row["clean_text"] for row in rows]
    bm25_scores = score_texts(query, texts)
    max_bm25 = max(bm25_scores) if bm25_scores else 0.0
    combined = {
        index: (0.4 * bm25_scores[index] / max_bm25 if max_bm25 else 0.0)
        for index in range(len(rows))
    }

    if embedder is not None:
        index_file = FaissIndex(cfg.index_dir / "samples.faiss")
        if index_file.exists:
            try:
                vector = embedder.embed([query])[0]
            except EmbeddingUnavailable:
                vector = None
            except Exception:
                logger.exception("样本检索向量化异常，降级 BM25")
                vector = None
            if vector:
                id_to_position = {row["id"]: position for position, row in enumerate(rows)}
                for sample_id, score in index_file.search(vector, max(top_k * 5, 10)):
                    position = id_to_position.get(sample_id)
                    if position is not None:
                        combined[position] += 0.6 * max(0.0, score)

    order = [
        position
        for position in sorted(combined, key=combined.get, reverse=True)
        if combined[position] > 0
    ][:top_k]
    return [
        {
            "sample_id": rows[position]["id"],
            "text": rows[position]["clean_text"],
            "fields": json.loads(rows[position]["fields_json"]),
            "confidence": rows[position]["confidence"],
            "score": round(combined[position], 4),
        }
        for position in order
    ]
