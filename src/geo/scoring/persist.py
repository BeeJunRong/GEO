"""r4 打分结果落库：scores upsert + 快照回写 + 矛盾进复核队列 + ACC 待补事实入 pending_facts（幂等）。"""
from __future__ import annotations

from typing import Any, Iterable

from ..content import evidence
from ..db import col
from ..facts import triples
from ..facts.store import usable_facts
from ..facts.versions import fact_marks
from ..llm.client import llm_conf
from ..utils.product_match import match_key, product_name
from ..utils.soft_delete import live
from ..verify import queue
from .layers import GLOBAL_WEIGHTS, apply_layer
from .r4 import RULE_VERSION, _brand_variants, score_snapshot

SAME_METRICS = "r4.7"  # 指标算法和现行规则一样的上一版，分数可以直接换算。以后改了指标的算法，要一起改掉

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
    """总分能不能和别的一起平均：核心指标缺了，或者算分的项里有没测到的，都不能。"""
    weights = score.get("layer_weights") or GLOBAL_WEIGHTS
    return score.get("score_status") == "insufficient_data" or any(STATUS[k] in weights for k in _lost(score))


STATUS = {"rank": "rank_pr", "recommend": "recommend", "acc": "acc"}  # 状态字段的前缀 -> 指标名


def _lost(score: dict[str, Any]) -> list[str]:
    """没测到的项，不管这一层拿不拿它算分。"""
    return [k for k in STATUS if score.get(f"{k}_status") == "unavailable"]


def score_pairs(scores: Iterable[dict[str, Any]]) -> list[tuple[bool, float | None]]:
    """给 mean_score 用的 [(提没提到品牌, 总分)]。常识题（F 层）单独看，不混进品牌的平均分。"""
    return [(bool((s["dimensions"].get("mention") or {}).get("score")), None if unmeasured(s) else s["total_score"])
            for s in scores if s.get("score_scope") != "common_sense_baseline"]


def relayer(score: dict[str, Any], intent_layer: str | None) -> None:
    """题目换了类型：指标已经测好，只重算权重，不问模型。"""
    col("scores").update_one({"_id": score["_id"]}, {"$set": apply_layer(score["dimensions"], intent_layer)})


def carry_over(product_id: str | None = None) -> int:
    """r4.8 只改了权重，指标的算法和 r4.7 一样：把 r4.7 的分数换算过来，不再问一遍模型。返回换算了几条。

    旧的那份留着不动，退回旧版还能用。该重打的（回答更新、品牌或事实改过）换算后照样会重打。
    """
    mine = {"product_id": product_id} if product_id else {}
    have = set(col("scores").distinct("snapshot_id", {"rule_version": RULE_VERSION, **mine}))
    old = [s for s in col("scores").find({"rule_version": SAME_METRICS, **mine}) if s["snapshot_id"] not in have]
    if not old:
        return 0
    keys = ("question_id", "question_set_version", "product_id")
    layers = {tuple(q.get(k) for k in keys): q.get("intent_layer") for q in col("questions").find(mine)}
    asked = {s["_id"]: tuple(s.get(k) for k in keys)
             for s in col("eval_snapshots").find(mine, {k: 1 for k in keys})}
    for s in old:
        doc = {**s, **apply_layer(s["dimensions"], layers.get(asked.get(s["snapshot_id"]))), "rule_version": RULE_VERSION}
        doc.pop("_id")
        col("scores").update_one({"snapshot_id": s["snapshot_id"], "rule_version": RULE_VERSION}, {"$setOnInsert": doc}, upsert=True)
    return len(old)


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
    if _lost(prev) and prev.get("tries", 1) < MAX_TRIES and (prev.get("llm_mode") != "off" or llm_conf()[0]):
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
    asked = col("questions").find_one({k: snapshot.get(k) for k in ("question_id", "question_set_version", "product_id")}) if acc_pending else None
    for p in acc_pending:
        evidence.add(doc.get("product_id"), p["entity"], p["need"], p["why"], source="acc",
                     gap={"question_id": snapshot.get("question_id")}, question=(asked or {}).get("text") or "")
    return doc
