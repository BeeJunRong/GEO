"""检索：先用向量，用不了或没命中再用关键词（BM25，纯 python）；开启后改用混合检索（docs/15 §4.1）。"""
from __future__ import annotations

import math
import re
from typing import Any

from ..facts.store import usable_facts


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


def vector_first(query: str, texts: list[str], top_k: int) -> list[tuple[float, int]]:
    """先用向量，向量用不了或没命中再用关键词。返回 [(分数, 第几条)]，分数没过门槛的不要。"""
    from . import embed
    try:
        vecs = embed.encode([query, *texts])
        hits = [(s, i) for i, s in enumerate((vecs[1:] @ vecs[0]).tolist()) if s >= 0.35]
    except Exception:  # noqa: BLE001  # 模型没装或加载失败
        hits = []
    if not hits:
        scores = _bm25(_tokens(query), [_tokens(t) for t in texts])
        hits = [(s, i) for i, s in enumerate(scores) if s >= 1.0]
    return sorted(hits, key=lambda x: -x[0])[:top_k]


def rank(query: str, texts: list[str], top_k: int) -> list[tuple[float, int]]:
    """写内容和知识库问答共用的检索。"""
    from .hybrid import search_or_none  # hybrid 用到本文件的打分函数，放在这里避免循环导入
    found = search_or_none(query, texts, top_k)
    return vector_first(query, texts, top_k) if found is None else found


def retrieve(query: str, top_k: int = 5, entity: str | None = None, *, product_id: str) -> list[dict[str, Any]]:
    """召回能用的 facts；都没过门槛就是查不到。"""
    facts = usable_facts(product_id, **({"entity": entity} if entity else {}))
    if not facts:
        return []
    texts = [f.get("entity", "") + " " + f.get("fact", "") for f in facts]
    return [facts[i] for _, i in rank(query, texts, top_k)]