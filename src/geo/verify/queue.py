"""矛盾复核队列：打分判出的每条「矛盾」等人看过，客户版报表才写（docs/23）。

一条是「某个回答里的一句话」对「某条事实当时的内容」，编号由这些算出来。所以重新打分不会重复进，
说法和事实都没变时人工结论还在；事实改过之后再判出来的，是新的一条。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ..db import col
from ..facts.store import usable
from ..facts.versions import fingerprint
from ..scoring.claims import CONTRADICTED, ERROR_TYPES
from ..scoring.quantities import normalize
from ..utils.snapshots import valid_snapshots
from ..utils.soft_delete import audit, live, now

RESULTS = ("said_wrong", "not_wrong", "fact_wrong")  # 确实说错了、没说错、是事实库该改
STATUSES = ("pending", "waiting", "done", "closed")
ERROR_NAMES = {"factual": "和事实不符", "outdated": "说的是旧情况", "confusion": "和别的产品或品牌弄混了",
               "overclaim": "夸大效果", "bad_comparison": "比较不成立", "fabricated": "没有的事"}


class NotReviewable(ValueError):
    """这条已经不用看了：重新打分后没了，或者事实后来改过。"""


def sync(snapshot: dict[str, Any], doc: dict[str, Any], facts: list[dict[str, Any]]) -> None:
    """一个回答打完分后更新队列：判出来的矛盾进来，这次没有的关掉。给 acc_items 补上 review_id。"""
    if doc["acc_status"] != "ok":  # 没抽出说法，不等于没有矛盾
        return
    by_id = {f.get("fact_id"): f for f in facts}
    seen = []
    for item in doc["acc_items"]:
        if item["verdict"] != CONTRADICTED:
            continue
        fact = by_id.get(item["fact_id"]) or {}
        mark = fingerprint(fact)
        key = [str(snapshot["_id"]), item["category"], normalize(item["span"]), item["fact_id"], mark]
        rid = "rq-" + hashlib.sha1(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:16]
        item["review_id"] = rid
        seen.append(rid)
        col("review_queue").update_one({"_id": rid}, {
            "$set": {"product_id": doc["product_id"], "snapshot_id": snapshot["_id"], "open": True, "updated_at": now(),
                     "question_set_version": snapshot.get("question_set_version"), "platform": snapshot.get("platform"),
                     "collect_round": snapshot.get("collect_round") or 1, "fact_mark": mark,
                     "fact": fact.get("fact"), "source_url": fact.get("source_url"),
                     **{k: item[k] for k in ("category", "claim", "span", "error_type", "method", "basis", "fact_id")}},
            "$setOnInsert": {"decision": None, "created_at": now()}}, upsert=True)
    col("review_queue").update_many({"snapshot_id": snapshot["_id"], "_id": {"$nin": seen}, "open": True},
                                    {"$set": {"open": False, "updated_at": now()}})


def entries(query: dict[str, Any]) -> list[dict[str, Any]]:
    """队列里的条目，带上问题、回答和现在的状态。回答或问题已经删掉的不列。

    current：最近一次打分还判为矛盾，事实没改过，那句话也还在回答里。人工结论只有这时才能给客户看。
    """
    docs = list(col("review_queue").find(live(query)).sort([("collect_round", -1), ("created_at", 1), ("_id", 1)]))
    snaps = {s["_id"]: (s, q) for s, q in valid_snapshots({"_id": {"$in": [d["snapshot_id"] for d in docs]}})}
    facts = {f["fact_id"]: f for f in col("brand_facts").find(live({"fact_id": {"$in": [d["fact_id"] for d in docs]}}))}
    out = []
    for d in docs:
        rid = d.pop("_id")
        if d["snapshot_id"] not in snaps:
            continue
        snap, question = snaps[d["snapshot_id"]]
        fact = facts.get(d["fact_id"])
        same = bool(fact) and usable(fact) and fingerprint(fact) == d["fact_mark"] and d["span"] in snap["raw_answer_full"]
        status = "done" if d["decision"] else "closed" if not d["open"] else "pending" if same else "waiting"
        out.append({**d, "review_id": rid, "status": status, "current": d["open"] and same,
                    "question_id": snap.get("question_id"), "question": (question or {}).get("text") or "",
                    "answer": snap["raw_answer_full"]})
    return out


def decide(review_id: str, result: str, actor: dict[str, Any], error_type: str | None = None, note: str = "") -> None:
    """记下人工结论。error_type 不填就用系统判的。"""
    if result not in RESULTS or error_type and error_type not in ERROR_TYPES:
        raise ValueError("没有这个选项")
    [entry] = entries({"_id": review_id}) or [None]
    if not entry or not entry["current"]:
        raise NotReviewable("这条已经不用复核了：重新打分后没有了，或者对应的事实改过。请刷新页面")
    old = entry["decision"]
    col("review_queue").update_one({"_id": review_id}, {"$set": {"decision": {
        "result": result, "error_type": (error_type or entry["error_type"]) if result == "said_wrong" else None,
        "note": note.strip(), "by": actor["username"], "at": now()}}})
    audit("contradiction_reviewed", actor=actor, target=review_id,
          detail={"result": result, "before": old and old["result"], "fact_id": entry["fact_id"]})


def decisions(review_ids: list[str]) -> dict[str, dict[str, Any]]:
    """人工结论 {编号: 结论}，没有结论的不在里面。"""
    found = col("review_queue").find(live({"_id": {"$in": review_ids}, "decision": {"$ne": None}}), {"decision": 1})
    return {d["_id"]: d["decision"] for d in found}


def sentence(answer: str, span: str) -> str:
    """那句话所在的整句原文，去掉加粗、标题这些排版符号。太长时只留前后一段。"""
    at = answer.find(span)
    if at < 0:
        return span
    ends = "。！？!?\n"
    start = max((answer.rfind(c, 0, at) for c in ends), default=-1) + 1
    stop = min((i for c in ends if (i := answer.find(c, at + len(span))) >= 0), default=len(answer) - 1) + 1
    if stop - start > 160:
        start, stop = max(start, at - 60), min(stop, at + len(span) + 60)
    return re.sub(r"[*#`]+", "", answer[start:stop]).strip()
