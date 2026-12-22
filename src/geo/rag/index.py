"""RAG 召回：BM25 over 已确认 facts（纯 python，无模型，保底方案 R3）；开启后改用混合检索。"""
from __future__ import annotations

import math
import re
from typing import Any

from ..db import col
from ..utils.soft_delete import live


def _tokens(text: str) -> list[str]:
    """CJK 按字切分 + ascii/数字按词切分（中文无空格，需字级 token）。"""
    text = (text or "").lower()
    toks: list[str] = []
    buf = ""
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff":
            if buf:
                toks.append(buf)
                buf = ""
            toks.append(ch)
        elif ch.isalnum():
            buf += ch
        else:
            if buf:
                toks.append(buf)
                buf = ""
    if buf:
        toks.append(buf)
    return toks


def _bm25(query_tokens: list[str], docs_tokens: list[list[str]],
          k1: float = 1.5, b: float = 0.75) -> list[float]:
    n = len(docs_tokens)
    if n == 0:
        return []
    avgdl = (sum(len(d) for d in docs_tokens) / n) or 1.0
    df: dict[str, int] = {}
    for d in docs_tokens:
        for t in set(d):
            df[t] = df.get(t, 0) + 1
    scores = []
    for d in docs_tokens:
        tf: dict[str, int] = {}
        for t in d:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t in query_tokens:
            if t not in tf:
                continue
            idf = math.log((n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5) + 1)
            s += idf * (tf[t] * (k1 + 1)) / (tf[t] + k1 * (1 - b + b * len(d) / avgdl))
        scores.append(s)
    return scores


def retrieve(query: str, top_k: int = 5, entity: str | None = None,
             min_score: float = 1.0, *, product_id: str) -> list[dict[str, Any]]:
    """召回已确认(confirmed!=False) facts，BM25 top-k；得分低于阈值视为无召回。"""
    q: dict[str, Any] = {"confirmed": {"$ne": False}, "product_id": product_id}
    if entity:
        q["entity"] = entity
    facts = list(col("brand_facts").find(live(q)))
    if not facts:
        return []
    texts = [f.get("entity", "") + " " + f.get("fact", "") for f in facts]
    from .hybrid import search_or_none  # hybrid 用到本文件的打分函数，放在这里避免循环导入
    if (found := search_or_none(query, texts, top_k)) is not None:
        return [facts[i] for _, i in found]
    scores = _bm25(_tokens(query), [_tokens(t) for t in texts])
    ranked = sorted(zip(scores, facts), key=lambda x: -x[0])
    return [f for s, f in ranked[:top_k] if s >= min_score]