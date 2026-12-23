"""混合检索：关键词和向量各搜一遍，按名次倒数合并，再用重排模型排一次（docs/15 §4.1）。

F1（EMNLP 2024）的结论是「混合检索加重排」最好，但它用的是加权合并和别的重排模型；
这里的名次合并和 bge-reranker-base 是我们自己选的，要用 tools/eval_retrieval.py 测过、确有提高才开启。
"""
from __future__ import annotations

import os
from typing import Any, Callable

from . import embed
from .index import _bm25, _tokens

MIN_BM25, MIN_SIM = 1.0, 0.35  # 和现在两条路各自的门槛一样：都没过就是查不到
CANDIDATES = 20                # 每一路最多取多少条去合并
RRF_K = 60                     # 名次合并的常用取值


def enabled() -> bool:
    """测过之前默认不开。"""
    return os.environ.get("GEO_RETRIEVAL") == "hybrid"


def _top(scores: list[float], floor: float) -> list[int]:
    return sorted((i for i, s in enumerate(scores) if s >= floor), key=lambda i: -scores[i])[:CANDIDATES]


def fuse(rankings: list[list[int]]) -> list[tuple[float, int]]:
    """名次倒数合并：两路的分数不能直接比，只比名次。"""
    total: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking, 1):
            total[i] = total.get(i, 0.0) + 1 / (RRF_K + rank)
    return sorted(((s, i) for i, s in total.items()), key=lambda x: (-x[0], x[1]))


def search(query: str, texts: list[str], top_k: int, *, encode: Callable[[list[str]], Any] | None = None,
           rerank: Callable[[str, list[str]], list[float]] | None = None) -> list[tuple[float, int]]:
    """返回 [(分数, 第几条)]。模型用不了时直接抛错，由调用处退回原来的做法。"""
    if not texts:
        return []
    vecs = (encode or embed.encode)([query, *texts])
    sims = (vecs[1:] @ vecs[0]).tolist()
    words = _bm25(_tokens(query), [_tokens(t) for t in texts])
    picked = [i for _, i in fuse([_top(words, MIN_BM25), _top(sims, MIN_SIM)])][:CANDIDATES]
    if not picked:
        return []
    scores = (rerank or embed.rerank)(query, [texts[i] for i in picked])
    return sorted(zip(map(float, scores), picked), key=lambda x: -x[0])[:top_k]


def search_or_none(query: str, texts: list[str], top_k: int) -> list[tuple[float, int]] | None:
    """没开启或模型用不了时返回 None，调用处照原来的做法查。"""
    if not enabled():
        return None
    try:
        return search(query, texts, top_k)
    except Exception:  # noqa: BLE001
        return None
