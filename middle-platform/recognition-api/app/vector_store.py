"""FAISS 索引封装。

每个任务一个索引文件；样本库用一个单独的全局索引。
内积 + 归一化向量 = 余弦相似度。索引缺失或损坏时返回空结果并记日志，
由检索层降级到 BM25。
"""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class FaissIndex:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._index = None

    @property
    def exists(self) -> bool:
        return self.path.exists()

    def _load(self):
        import faiss

        try:
            self._index = faiss.read_index(str(self.path))
        except Exception as exc:
            logger.warning("FAISS 索引读取失败，按不可用处理：%s（%s）", self.path, exc)
            self._index = None
        return self._index

    def _create(self, dim: int):
        import faiss

        self._index = faiss.IndexIDMap2(faiss.IndexFlatIP(dim))
        return self._index

    def reset(self) -> None:
        self._index = None
        if self.path.exists():
            try:
                self.path.unlink()
            except OSError as exc:
                logger.warning("删除旧 FAISS 索引失败：%s（%s）", self.path, exc)

    def add(self, ids: list[int], vectors: list[list[float]]) -> None:
        if not ids:
            return
        import faiss
        import numpy as np

        matrix = np.asarray(vectors, dtype="float32")
        # reset() 之后文件已删除，直接新建；文件存在时才按追加读取
        index = self._load() if self.exists else None
        if index is None or index.d != matrix.shape[1]:
            index = self._create(matrix.shape[1])
        index.add_with_ids(matrix, np.asarray(ids, dtype="int64"))
        self._index = index

    def search(self, vector: list[float], k: int) -> list[tuple[int, float]]:
        import numpy as np

        index = self._index or (self._load() if self.exists else None)
        if index is None or index.ntotal == 0:
            return []
        try:
            scores, ids = index.search(
                np.asarray([vector], dtype="float32"), max(1, k)
            )
        except Exception as exc:
            logger.warning("FAISS 检索失败，按不可用处理：%s（%s）", self.path, exc)
            return []
        return [
            (int(item_id), float(score))
            for item_id, score in zip(ids[0], scores[0])
            if item_id != -1
        ]

    def save(self) -> None:
        if self._index is None:
            return
        import faiss

        self.path.parent.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(self.path))
