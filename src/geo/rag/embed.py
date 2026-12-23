"""本地向量模型和重排模型（sentence-transformers）。装不上或下载失败时直接抛错，由调用处退回关键词。"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
MODEL = os.environ.get("GEO_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
RERANK_MODEL = "BAAI/bge-reranker-base"


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL)


@lru_cache(maxsize=1)
def _reranker():
    from sentence_transformers import CrossEncoder
    return CrossEncoder(RERANK_MODEL, max_length=512)


def encode(texts: list[str]) -> Any:
    """每条文字一个长度为 1 的向量，点乘就是相似度。"""
    return _model().encode(texts, normalize_embeddings=True)


def rerank(query: str, texts: list[str]) -> list[float]:
    return [float(s) for s in _reranker().predict([(query, t) for t in texts])]
