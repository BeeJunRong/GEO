"""输入写法→库中真实产品自动匹配（问句集/知识库共用）：相等 > 包含 > 模糊。"""
from __future__ import annotations

import difflib
from typing import Any

from ..db import col

MATCH_THRESHOLD = 0.6  # 模糊匹配阈值（相等/包含优先）


def product_variants(prod: dict[str, Any] | None) -> list[str]:
    """产品品牌写法集合：名称 + match.names/aliases（去重）。"""
    if not prod:
        return []
    m = prod.get("match") or {}
    words: list[str] = []
    for w in [prod.get("name")] + list(m.get("names") or []) + list(m.get("aliases") or []):
        w = str(w).strip()
        if w and w not in words:
            words.append(w)
    return words


def match_product(query: str) -> dict[str, Any] | None:
    """把用户输入的品牌/产品写法自动匹配到库中真实产品（名称/别名：相等>包含>模糊）。"""
    q = (query or "").strip().lower()
    if not q:
        return None
    from .soft_delete import live
    best: dict[str, Any] | None = None
    best_ratio = 0.0
    for p in col("products").find(live({"status": {"$ne": "archived"}})):
        for v in product_variants(p):
            v = v.lower()
            if q == v:
                return p
            ratio = 0.9 if (q in v or v in q) else difflib.SequenceMatcher(None, q, v).ratio()
            if ratio > best_ratio:
                best, best_ratio = p, ratio
    return best if best_ratio >= MATCH_THRESHOLD else None
