"""文本向量化。

默认 BGE-M3；本地没装 `sentence-transformers` 或模型未下载时抛
`EmbeddingUnavailable`，由检索层降级到 BM25，不影响解析与抽取。
"""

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

    def _ensure_model(self):
        if self._model is not None:
            return self._model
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
            vectors = model.encode(
                texts, normalize_embeddings=True, batch_size=16, show_progress_bar=False
            )
        except Exception as exc:
            raise EmbeddingUnavailable(f"向量化失败：{exc}") from exc
        return [list(map(float, vector)) for vector in vectors]


def get_embedder(settings: Settings) -> Embedder:
    return BGEM3Embedder(settings.embedding_model)
