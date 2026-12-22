"""r4 打分结果落库：scores upsert + 快照回写 + ACC 待补事实入 pending_facts（幂等）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from .r4 import score_snapshot


def load_scoring_inputs(product_id: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """brand_word=产品名；brand_match=产品 match/competitors 配置（B3 产品即品牌）；fact_entries=已确认事实。"""
    prod = col("products").find_one({"product_id": product_id})
    if not prod or not prod.get("name"):
        raise ValueError(f"产品不存在或缺名称：{product_id}")
    brand_word = str(prod["name"])
    match = prod.get("match") or {}
    brand_match = {"names": match.get("names") or [brand_word],
                   "aliases": match.get("aliases") or [],
                   "exclude": match.get("exclude") or [],
                   "competitors": prod.get("competitors") or []}
    from ..utils.soft_delete import live
    fact_entries = list(col("brand_facts").find(live({"product_id": product_id, "confirmed": True})))
    return brand_word, fact_entries, brand_match


def score_and_store(snapshot: dict[str, Any], brand_word: str,
                    fact_entries: list[dict[str, Any]], llm_enabled: bool = True,
                    brand_match: dict[str, Any] | None = None) -> dict[str, Any]:
    """打分并落库，返回 score 文档。异常由调用方按 TraceabilityError/ValueError 分类处理。"""
    doc, acc_pending, writeback = score_snapshot(snapshot, brand_word,
                                                 fact_entries=fact_entries, llm_enabled=llm_enabled,
                                                 brand_match=brand_match)
    col("scores").update_one({"snapshot_id": snapshot["_id"], "rule_version": doc["rule_version"]},
                             {"$set": doc}, upsert=True)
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
