"""资料变了，哪些发出去的文章要改（docs/29 §18）。

每篇审核时都记下了引用的事实是什么内容（fact_marks），现在再比一次就知道哪几条变了。只提醒，不自动改、不自动撤：改不改由人定。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..facts.store import usable_facts
from ..facts.versions import fact_marks, fingerprint
from ..publish.records import standing
from ..utils.soft_delete import audit, live

SHOWN = 100


def _marks(product_id: str) -> dict[str, str]:
    return fact_marks(usable_facts(product_id))


def _then(record: dict[str, Any]) -> dict[str, str]:
    """这一篇按哪份资料算是对的：审核时的，或者后来有人看过、说不用改时的。"""
    reviewed = ((record.get("reviews") or {}).get("fact") or {}).get("fact_marks") or {}
    return {**reviewed, **{k: v for k, v in (record.get("facts_seen") or {}).items() if k in reviewed}}


def _old_text(fact_id: str, mark: str, now: dict[str, Any] | None) -> str:
    """当时那条写的是什么。"""
    if now and fingerprint(now) == mark:
        return now["fact"]
    for h in col("fact_history").find({"fact_id": fact_id}).sort("at", -1):
        if fingerprint(h["fact"]) == mark:
            return h["fact"]["fact"]
    return ""


def _why(fact: dict[str, Any] | None, usable: bool) -> str:
    if not fact:
        return "这条资料删掉了"
    if usable:
        return "这条资料改过"
    if fact.get("resolved_by"):
        return "这条和别的矛盾，判了不用它"
    return "这条资料还没确认" if fact.get("confirmed") is False else "这条资料过期了"


def _changes(record: dict[str, Any], marks: dict[str, str]) -> list[dict[str, str]]:
    out = []
    for fact_id, mark in _then(record).items():
        if marks.get(fact_id, "") == mark:
            continue
        found = col("brand_facts").find_one({"fact_id": fact_id})
        fact = found if found and not found.get("deleted_at") else None
        out.append({"fact_id": fact_id, "why": _why(fact, fact_id in marks), "was": _old_text(fact_id, mark, found), "now": fact["fact"] if fact and fact_id in marks else ""})
    return out


def listing(product_id: str) -> list[dict[str, Any]]:
    """还在网上、引用的资料变了的文章，先发的在前。"""
    marks, rows = _marks(product_id), []
    for r in col("publish_records").find(standing({"product_id": product_id})).sort("published_at", 1):
        if not (changes := _changes(r, marks)):
            continue
        draft = col("content_drafts").find_one(live({"draft_id": r["draft_id"]}), {"rev": 1, "kind": 1}) or {}
        rows.append({"record_id": r["record_id"], "draft_id": r["draft_id"] if draft else None, "hub": draft.get("kind") == "hub", "rev": r.get("rev") or 1, "draft_rev": draft.get("rev") or 1,
                     "title": (r.get("content") or {}).get("title") or r.get("published_url") or "", "url": r.get("published_url"), "channel": r.get("channel"),
                     "published_at": r.get("published_at"), "changes": changes})
    return rows[:SHOWN]


def seen(record: dict[str, Any], user: dict[str, Any]) -> None:
    """看过了，这一篇不用改。以后资料再变还会提醒。"""
    marks = _marks(record["product_id"])
    now = {fact_id: marks.get(fact_id, "") for fact_id in _then(record)}
    col("publish_records").update_one({"record_id": record["record_id"]}, {"$set": {"facts_seen": now, "facts_seen_by": user["username"], "facts_seen_at": datetime.now(timezone.utc)}})
    audit("stale_article_kept", actor=user, target=record["record_id"])


def remind(day: str, who: dict[str, Any]) -> None:
    """每个品牌有要改的旧文章时，建一条任务。上一条还没做完就不再建。"""
    from ..work import tasks
    for p in col("products").find(live({})):
        if not (rows := listing(p["product_id"])):
            continue
        mark = {"_id": f"stale:{p['product_id']}"}
        last = col("settings").find_one(mark) or {}
        now = sorted(f"{r['record_id']}:{c['fact_id']}:{c['now']}" for r in rows for c in r["changes"])
        busy = last.get("task_id") and col("tasks").find_one(live({"task_id": last["task_id"], "status": {"$in": tasks.OPEN}}))
        if busy or last.get("about") == now:  # 同一批已经提醒过，人也处理过那条任务了
            continue
        made = tasks.create(p["product_id"], {"title": f"资料变了，有 {len(rows)} 篇发出去的文章要看一看", "kind": "page", "due": day,
                                              "note": "到「优化 › 发布」最上面看是哪几篇、哪条资料变了。要改的改稿重新审再发，不用改的点「看过了，不用改」"}, who)
        col("settings").update_one(mark, {"$set": {"task_id": made["task_id"], "about": now}}, upsert=True)
