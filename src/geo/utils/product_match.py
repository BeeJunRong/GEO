"""产品与品牌写法：输入写法匹配到库中产品（相等 > 包含 > 模糊），以及品牌提及判定。"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from typing import Any

from ..db import col
from .soft_delete import live

MATCH_THRESHOLD = 0.6  # 模糊匹配阈值（相等/包含优先）
# 试点题集 v1.yaml 所属的产品；早期没有 product_id 的数据也归它。只用于这两处，不当作缺省产品。
BASELINE_PRODUCT_ID = "p-huawei-phone"


def own(product_id: str) -> Any:
    """按品牌查数据的条件。早期没有 product_id 的数据只归试点品牌，别的品牌看不到也删不掉。"""
    return {"$in": [product_id, None]} if product_id == BASELINE_PRODUCT_ID else product_id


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


def excluded_words(prod: dict[str, Any] | None) -> list[str]:
    """剔除词：出现了也不算品牌提及（品牌叫「甲」时的「甲云」）。"""
    return [str(w).strip() for w in ((prod or {}).get("match") or {}).get("exclude") or [] if str(w).strip()]


class ProductNotFound(ValueError):
    """产品不存在、已删除或没有名称。接口层统一转 404。"""


def _live_product(product_id: str) -> dict[str, Any]:
    prod = col("products").find_one(live({"product_id": product_id}))
    if not prod or not str(prod.get("name") or "").strip():
        raise ProductNotFound(f"产品不存在、已删除或缺名称：{product_id}")
    return prod


def product_name(product_id: str) -> str:
    """产品名就是品牌名；查不到就报错，不用别的品牌顶替。"""
    return str(_live_product(product_id)["name"]).strip()


def brand_config(product_id: str) -> tuple[list[str], list[str]]:
    """(品牌写法, 剔除词)；产品不存在或缺名称时报错。"""
    prod = _live_product(product_id)
    return product_variants(prod), excluded_words(prod)


def _any_case(word: str) -> bool:
    """英文写法不分大小写。三个字母以内的太容易撞上普通单词，要完全一样。"""
    return len(re.findall("[A-Za-z]", word)) > 3


def find_mentions(text: str | None, words: list[str], exclude: list[str] | None = None) -> list[dict[str, Any]]:
    """品牌在文本里的命中片段 [{"text", "start"}]，按位置排序。落在剔除词内部的不算，重叠时取较长的写法。

    大小写不同的也算，但前后不能还连着字母：品牌叫 Mate 时，estimate 不算。
    """
    text = text or ""

    def spans(w: str) -> list[tuple[int, int]]:
        found = {m.start() for m in re.finditer(f"(?={re.escape(w)})", text)}
        if _any_case(w):
            found |= {m.start() for m in re.finditer(f"(?<![A-Za-z])(?={re.escape(w)}(?![A-Za-z]))", text, re.I | re.A)}
        return [(a, a + len(w)) for a in sorted(found)]

    blocked = [s for w in exclude or [] if w for s in spans(w)]
    taken: list[tuple[int, int]] = []
    for w in sorted({w for w in words if w}, key=len, reverse=True):
        for a, b in spans(w):
            if any(x <= a and b <= y for x, y in blocked) or any(a < y and x < b for x, y in taken):
                continue
            taken.append((a, b))
    return [{"text": text[a:b], "start": a} for a, b in sorted(taken)]


def match_key(words: list[str], exclude: list[str] | None = None) -> str:
    """品牌配置的指纹。配置改了指纹就变，据此找出要重新判定的回答。"""
    raw = json.dumps([sorted(set(words)), sorted(set(exclude or []))], ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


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
