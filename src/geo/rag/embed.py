"""本地 embedding 召回（sentence-transformers, bge-small-zh）；不可用/无命中返回 None 由 BM25 保底。"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

import numpy as np

from ..db import col

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
MODEL = os.environ.get("GEO_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL)


def recall_vector(question: str, top_k: int = 5, threshold: float = 0.35) -> tuple[list, list[dict]] | None:
    """embedding 召回 doc_chunks → (hits, sources)；不可用/无命中返回 None。"""
    try:
        chunks = list(col("doc_chunks").find())
        if not chunks:
            return None
        texts = [c["text"][:500] for c in chunks]
        qv = _model().encode([question], normalize_embeddings=True)[0]
        cv = _model().encode(texts, normalize_embeddings=True)
        sims = cv @ qv
        order = np.argsort(-sims)[:top_k]
        hits = [(float(sims[i]), chunks[i]) for i in order if sims[i] >= threshold]
        if not hits:
            return None
        docs = {d["doc_id"]: d for d in col("documents").find()}
        sources = [{"doc_id": c["doc_id"],
                    "filename": docs.get(c["doc_id"], {}).get("filename"),
                    "locator": c["locator"], "excerpt": c["text"][:200]}
                   for _s, c in hits]
        return hits, sources
    except Exception:  # noqa: BLE001
        return None