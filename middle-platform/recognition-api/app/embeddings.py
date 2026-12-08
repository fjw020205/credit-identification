"""文本向量化。

只加载本地目录里的模型权重（`EMBEDDING_MODEL`，当前为 bge-small-zh-v1.5）；
未安装依赖、目录不存在或加载失败时抛 `EmbeddingUnavailable`，检索层降级 BM25。
"""

import os
import threading
from typing import Protocol

from .config import Settings


class EmbeddingUnavailable(RuntimeError):
    """向量模型不可用（未安装依赖或权重加载失败）。"""


class Embedder(Protocol):
    model_name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class BGEM3Embedder:
    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None
        # 同步请求跑在线程池里，模型加载和推理都串行化，避免重复加载
        self._lock = threading.Lock()

    def _ensure_model(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            # 只加载本地已下载的权重：报告数据不出网，模型也不在请求期联网下载
            if not os.path.isdir(self.model_name):
                raise EmbeddingUnavailable(
                    f"向量模型未下载到本地：{self.model_name}"
                )
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError:
                raise EmbeddingUnavailable(
                    "未安装 sentence-transformers，向量检索不可用"
                ) from None
            try:
                self._model = SentenceTransformer(self.model_name)
            except Exception as exc:
                raise EmbeddingUnavailable(f"加载向量模型失败：{exc}") from exc
            return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self._ensure_model()
        try:
            with self._lock:
                vectors = model.encode(
                    texts,
                    normalize_embeddings=True,
                    batch_size=16,
                    show_progress_bar=False,
                )
        except Exception as exc:
            raise EmbeddingUnavailable(f"向量化失败：{exc}") from exc
        return [list(map(float, vector)) for vector in vectors]


_EMBEDDERS: dict[str, Embedder] = {}


def get_embedder(settings: Settings) -> Embedder:
    """按模型名复用同一位嵌入器，避免每次请求重新加载权重。"""
    embedder = _EMBEDDERS.get(settings.embedding_model)
    if embedder is None:
        embedder = BGEM3Embedder(settings.embedding_model)
        _EMBEDDERS[settings.embedding_model] = embedder
    return embedder
