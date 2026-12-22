"""r4 打分结果落库：scores upsert + 快照回写 + ACC 待补事实入 pending_facts（幂等）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.product_match import match_key, product_name
from ..utils.soft_delete import live
from .r4 import _brand_variants, score_snapshot

MAX_TRIES = 3  # 没测到的最多打几次：多半是模型一时超时，但有的回答怎么问都抽不出来。模型服务连不上的不算次数


def load_scoring_inputs(product_id: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """brand_word=产品名；brand_match=产品 match 配置（B3 产品即品牌）；fact_entries=已确认事实。"""
    brand_word = product_name(product_id)
    match = col("products").find_one(live({"product_id": product_id})).get("match") or {}
    brand_match = {"names": match.get("names") or [brand_word],
                   "aliases": match.get("aliases") or [],
                   "exclude": match.get("exclude") or []}
    fact_entries = list(col("brand_facts").find(live({"product_id": product_id, "confirmed": True})))
    return brand_word, fact_entries, brand_match


def needs_scoring(snapshot: dict[str, Any], prev: dict[str, Any] | None, key: str) -> bool:
    """没打过分、回答比分数新、品牌配置（名称/别名/剔除词）改过，或上次有没测到的，都要重新判定。"""
    if not prev or prev.get("match_key") != key:
        return True
    missing = any(prev.get(f"{k}_status") == "unavailable" for k in ("rank", "recommend", "acc"))
    if missing and prev.get("tries", 1) < MAX_TRIES:
        return True
    at, collected = prev.get("computed_at"), snapshot.get("collected_at")
    return bool(at and collected and at < collected)


def scoring_key(brand_word: str, brand_match: dict[str, Any] | None) -> str:
    return match_key(_brand_variants(brand_word, brand_match), (brand_match or {}).get("exclude"))


def score_and_store(snapshot: dict[str, Any], brand_word: str,
                    fact_entries: list[dict[str, Any]], llm_enabled: bool = True,
                    brand_match: dict[str, Any] | None = None) -> dict[str, Any]:
    """打分并落库，返回 score 文档。异常由调用方按 TraceabilityError/ValueError 分类处理。"""
    doc, acc_pending, writeback = score_snapshot(snapshot, brand_word,
                                                 fact_entries=fact_entries, llm_enabled=llm_enabled,
                                                 brand_match=brand_match)
    col("scores").update_one({"snapshot_id": snapshot["_id"], "rule_version": doc["rule_version"]},
                             {"$set": doc, "$inc": {"tries": 0 if doc["llm_down"] else 1}}, upsert=True)
    if writeback:
        col("eval_snapshots").update_one({"_id": snapshot["_id"]}, {"$set": writeback})
    for p in acc_pending:
        if col("pending_facts").find_one({"entity": p["entity"], "missing_desc": p["missing_desc"],
                                          "source": "acc", "status": "pending"}):
            continue
        col("pending_facts").insert_one({
            "pending_id": f"pf-{uuid.uuid4().hex[:8]}", "gap_id": None,
            "entity": p["entity"], "missing_desc": p["missing_desc"], "source": "acc",
            "status": "pending", "product_id": doc.get("product_id"),
            "created_at": datetime.now(timezone.utc),
        })
    return doc
