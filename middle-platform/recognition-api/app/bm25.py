"""轻量 BM25 检索。

中文按“单字 + 相邻二字”切分，英文/数字按词；不依赖分词模型。
索引文件或向量模型不可用时，这是检索的降级路径。
"""

import math
import re
from collections import Counter

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(text.lower()):
        chunk = match.group()
        if chunk[0].isascii():
            tokens.append(chunk)
            continue
        tokens.extend(chunk)
        tokens.extend(chunk[index : index + 2] for index in range(len(chunk) - 1))
    return tokens


class BM25:
    def __init__(self, documents: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.documents = documents
        self.k1 = k1
        self.b = b
        self.doc_lengths = [len(document) for document in documents]
        self.avg_length = (
            sum(self.doc_lengths) / len(self.doc_lengths) if documents else 0.0
        )
        self.term_freqs = [Counter(document) for document in documents]
        document_freq: Counter = Counter()
        for document in documents:
            document_freq.update(set(document))
        total = len(documents)
        self.idf = {
            term: math.log(1 + (total - freq + 0.5) / (freq + 0.5))
            for term, freq in document_freq.items()
        }

    def scores(self, query_tokens: list[str]) -> list[float]:
        scores = [0.0] * len(self.documents)
        for term in query_tokens:
            idf = self.idf.get(term)
            if idf is None:
                continue
            for index, freqs in enumerate(self.term_freqs):
                frequency = freqs.get(term, 0)
                if not frequency:
                    continue
                length = self.doc_lengths[index] or 1
                denominator = frequency + self.k1 * (
                    1 - self.b + self.b * length / (self.avg_length or 1)
                )
                scores[index] += idf * frequency * (self.k1 + 1) / denominator
        return scores


def score_texts(query: str, texts: list[str]) -> list[float]:
    if not texts:
        return []
    return BM25([tokenize(text) for text in texts]).scores(tokenize(query))
