"""r4 打分结果落库：scores upsert + 快照回写 + 矛盾进复核队列 + ACC 待补事实入 pending_facts（幂等）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..facts import triples
from ..facts.store import usable_facts
from ..facts.versions import fact_marks
from ..llm.client import llm_conf
from ..utils.product_match import match_key, product_name
from ..utils.soft_delete import live
from ..verify import queue
from .r4 import _brand_variants, score_snapshot

MAX_TRIES = 3  # 没测到的最多打几次：多半是模型一时超时，但有的回答怎么问都抽不出来。没配模型、模型连不上的不算次数


def load_scoring_inputs(product_id: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """brand_word=产品名；brand_match=产品 match 配置（B3 产品即品牌）；fact_entries=能用的事实，含过期的。"""
    brand_word = product_name(product_id)
    match = col("products").find_one(live({"product_id": product_id})).get("match") or {}
    brand_match = {"names": match.get("names") or [brand_word],
                   "aliases": match.get("aliases") or [],
                   "exclude": match.get("exclude") or []}
    triples.fill(product_id)
    return brand_word, usable_facts(product_id, expired=True), brand_match


def unmeasured(score: dict[str, Any]) -> bool:
    """核心指标不可用或层内分不足时，不能和完整分数一起平均。"""
    return score.get("score_status") == "insufficient_data" or any(
        score.get(f"{k}_status") == "unavailable" for k in ("rank", "recommend", "acc")
    )


def reviewed(score: dict[str, Any]) -> bool:
    """抽检的人工意见还算不算数：看过之后又重新打过分的，看的是旧结果，要再看一次。"""
    at = (score.get("manual_review") or {}).get("reviewed_at")
    return bool(at) and at >= score["computed_at"]


def needs_scoring(snapshot: dict[str, Any], prev: dict[str, Any] | None, key: str,
                  marks: dict[str, str] | None = None) -> bool:
    """没打过分、回答比分数新、品牌配置（名称/别名/剔除词）改过，或上次有没测到的，都要重新判定。

    marks 是现在能用的事实（fact_marks）：上次引用的事实改了、删了、裁决后不用了，也要重新判。
    """
    if not prev or prev.get("match_key") != key:
        return True
    if marks is not None and any(marks.get(fid) != mark for fid, mark in prev.get("cited_facts") or []):
        return True
    if unmeasured(prev) and prev.get("tries", 1) < MAX_TRIES and (prev.get("llm_mode") != "off" or llm_conf()[0]):
        return True  # 上次没配模型、现在还是没配，再打也一样
    at, collected = prev.get("computed_at"), snapshot.get("collected_at")
    return bool(at and collected and at < collected)


def scoring_key(brand_word: str, brand_match: dict[str, Any] | None) -> str:
    return match_key(_brand_variants(brand_word, brand_match), (brand_match or {}).get("exclude"))


def score_and_store(snapshot: dict[str, Any], brand_word: str,
                    fact_entries: list[dict[str, Any]], llm_enabled: bool = True,
                    brand_match: dict[str, Any] | None = None,
                    intent_layer: str | None = None) -> dict[str, Any]:
    """打分并落库，返回 score 文档。异常由调用方按 TraceabilityError/ValueError 分类处理。"""
    doc, acc_pending, writeback = score_snapshot(snapshot, brand_word,
                                                 fact_entries=fact_entries, llm_enabled=llm_enabled,
                                                 brand_match=brand_match, intent_layer=intent_layer)
    queue.sync({**snapshot, **writeback}, doc, fact_entries)
    marks = fact_marks(fact_entries)
    # 复核队列里还开着的也算：有的这次没有重新判，它对的事实改了，同样要重新打分
    cited = {i["fact_id"] for i in doc["acc_items"]} | set(col("review_queue").distinct("fact_id", {"snapshot_id": snapshot["_id"], "open": True}))
    doc["cited_facts"] = [[fid, marks[fid]] for fid in sorted(cited & marks.keys())]
    col("scores").update_one({"snapshot_id": snapshot["_id"], "rule_version": doc["rule_version"]},
                             {"$set": doc, "$inc": {"tries": 0 if doc["llm_down"] or doc["llm_mode"] == "off" else 1}}, upsert=True)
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
