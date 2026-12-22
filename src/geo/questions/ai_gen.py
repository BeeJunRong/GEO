"""AI 生成基准问句 + 批量加入 + 确认（docs/18）。

两版制：formal=正式题库（冻结）/candidate=候选题（draft）。
LLM 生成与批量加入只进 candidate；确认=并入 formal（frozen=true）。
校验：去重、品牌词≤20%、意图层覆盖（生成时提示）。
"""
from __future__ import annotations

import difflib
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..llm.client import LLMError, complete_json

BRAND = "华为手机"
FORMAL_VERSION = "formal"
CANDIDATE_VERSION = "candidate"
DUP_THRESHOLD = 0.8  # 相似度阈值：与已有问句 ratio>=0.8 视为重复
MATCH_THRESHOLD = 0.6  # 品牌输入→真实产品 模糊匹配阈值（相等/包含优先）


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
    from ..utils.soft_delete import live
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


def _is_dup(text: str, existing: list[str], threshold: float = DUP_THRESHOLD) -> bool:
    """与已有问句做文字相似度检查（difflib），防生成/加入重复问题。"""
    for e in existing:
        if difflib.SequenceMatcher(None, text, e).ratio() >= threshold:
            return True
    return False

SYS = ("你是评测问句设计师。为品牌生成基准问句，输出 JSON：{\"questions\":["
       "{\"text\":..,\"intent_layer\":\"A-G\",\"contains_brand_word\":bool,"
       "\"is_time_sensitive\":bool,\"tier\":\"quick|standard\"}]}。"
       "要求：覆盖意图层、品牌词占比≤20%、去重、中文。quick 为快速测试子集。")


def generate(brand: str | None = None, competitor: str | None = None, count: int = 10,
             intent_layers: list[str] | None = None, language: str = "zh",
             product_id: str = "p-huawei-phone") -> dict[str, Any]:
    prod = col("products").find_one({"product_id": product_id}) or {}
    variants = product_variants(prod) or ([brand] if brand else [BRAND])
    brand_word = brand if brand in variants else (prod.get("name") or brand or BRAND)
    others = [v for v in variants if v != brand_word]
    layers = intent_layers or ["A", "B", "C", "D", "E", "F", "G"]
    user = (f"品牌={brand_word}" + (f"（写法还包括：{'、'.join(others)}）" if others else "")
            + (f" 竞品={competitor}" if competitor else "")
            + f" 数量={count} 意图层={','.join(layers)} 语言={language}")
    out = complete_json(SYS, user)
    qs = out.get("questions") or []
    existing = [q["text"] for q in col("questions").find({"product_id": product_id})]
    added = skipped = brand_n = 0
    for q in qs[:count]:
        text = (q.get("text") or "").strip()
        if not text or _is_dup(text, existing):
            skipped += 1
            continue
        existing.append(text)
        cb = any(v in text for v in variants)
        col("questions").insert_one({
            "question_id": f"q-{uuid.uuid4().hex[:8]}", "question_set_version": CANDIDATE_VERSION,
            "text": text, "intent_layer": q.get("intent_layer") or "A",
            "contains_brand_word": cb, "is_time_sensitive": bool(q.get("is_time_sensitive")),
            "status": "draft", "source": "ai", "frozen": False, "product_id": product_id,
            "created_at": datetime.now(timezone.utc),
        })
        added += 1
        if cb:
            brand_n += 1
    warnings = []
    if added and brand_n / added > 0.2:
        warnings.append(f"品牌词占比 {brand_n / added:.0%} > 20%")
    layers_got = {q.get("intent_layer") for q in qs[:count]}
    missing = [l for l in layers if l not in layers_got]
    if missing:
        warnings.append(f"意图层未覆盖: {missing}")
    return {"version": CANDIDATE_VERSION, "added": added, "skipped": skipped,
            "brand_ratio": round(brand_n / added, 3) if added else 0, "warnings": warnings}


def batch_add(version: str = CANDIDATE_VERSION, items: list[str] | None = None,
              product_id: str = "p-huawei-phone") -> dict[str, Any]:
    items = items or []
    variants = product_variants(col("products").find_one({"product_id": product_id})) or [BRAND]
    existing = [q["text"] for q in col("questions").find({"product_id": product_id})]
    added = skipped = 0
    for text in items:
        text = (text or "").strip()
        if not text or _is_dup(text, existing):
            skipped += 1
            continue
        existing.append(text)
        col("questions").insert_one({
            "question_id": f"q-{uuid.uuid4().hex[:8]}", "question_set_version": version,
            "text": text, "intent_layer": "A", "contains_brand_word": any(v in text for v in variants),
            "is_time_sensitive": False, "status": "draft", "source": "manual",
            "frozen": False, "product_id": product_id,
            "created_at": datetime.now(timezone.utc),
        })
        added += 1
    return {"version": version, "added": added, "skipped": skipped}


def confirm(ids: list[str] | None = None, version: str = CANDIDATE_VERSION,
            product_id: str | None = None) -> int:
    """确认=候选题并入正式池 formal（frozen=true）。product_id 限定只确认本产品的草稿。"""
    q: dict[str, Any] = {"status": "draft", "question_set_version": version}
    if ids:
        q["question_id"] = {"$in": ids}
    if product_id:
        q["product_id"] = product_id
    return col("questions").update_many(
        q, {"$set": {"question_set_version": FORMAL_VERSION, "status": "frozen", "frozen": True}}
    ).modified_count