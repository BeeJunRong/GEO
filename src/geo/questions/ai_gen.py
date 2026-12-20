"""AI 生成基准问句 + 批量加入 + 确认（docs/18）。

LLM 单次生成候选（draft，source=ai）；批量加入（source=manual）；确认→frozen。
校验：去重、品牌词≤20%、意图层覆盖（生成时提示）。新增入新版本 v2，不改 frozen v1。
"""
from __future__ import annotations

import difflib
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..llm.client import LLMError, complete_json

BRAND = "华为手机"
NEW_VERSION = "v2"
DUP_THRESHOLD = 0.8  # 相似度阈值：与已有问句 ratio>=0.8 视为重复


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


def generate(brand: str = BRAND, competitor: str | None = None, count: int = 10,
             intent_layers: list[str] | None = None, language: str = "zh",
             product_id: str = "p-huawei-phone") -> dict[str, Any]:
    layers = intent_layers or ["A", "B", "C", "D", "E", "F", "G"]
    user = (f"品牌={brand}" + (f" 竞品={competitor}" if competitor else "")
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
        cb = bool(q.get("contains_brand_word"))
        col("questions").insert_one({
            "question_id": f"q-{uuid.uuid4().hex[:8]}", "question_set_version": NEW_VERSION,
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
    return {"version": NEW_VERSION, "added": added, "skipped": skipped,
            "brand_ratio": round(brand_n / added, 3) if added else 0, "warnings": warnings}


def batch_add(version: str, items: list[str], product_id: str = "p-huawei-phone") -> dict[str, Any]:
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
            "text": text, "intent_layer": "A", "contains_brand_word": BRAND in text,
            "is_time_sensitive": False, "status": "draft", "source": "manual",
            "frozen": False, "product_id": product_id,
            "created_at": datetime.now(timezone.utc),
        })
        added += 1
    return {"version": version, "added": added, "skipped": skipped}


def confirm(ids: list[str] | None = None, version: str | None = None) -> int:
    q: dict[str, Any] = {"status": "draft"}
    if ids:
        q["question_id"] = {"$in": ids}
    if version:
        q["question_set_version"] = version
    return col("questions").update_many(q, {"$set": {"status": "frozen", "frozen": True}}).modified_count