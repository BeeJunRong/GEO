"""专题：把发在官网上、讲同一件事的文章收成一页，隔一阵看一看要不要更新。docs/29 §14。

专题是一种特殊的稿（content_drafts 里 kind 为 hub），两人审核、选标识、发布、重发、留档都用现有的一套。
和普通稿不同的是：正文后面带着一组文章，改了以后更新网站上原来那一页，不另发一篇。
开头由人写，系统不调用模型。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import col
from ..facts.store import usable_facts
from ..publish.accounts import BadInput
from ..publish.platforms import PLATFORMS
from ..publish.records import standing
from ..report.rivals import config
from ..report.sources import main_site
from ..utils.product_match import product_name
from ..utils.soft_delete import audit, live
from .redlines import tips
from .review import FIELDS, UNREVIEWED, EditRejected, ReviewError, publish_block, version_of
from .verifier import number_problems, verify_draft
from .voice import voice_of

HUB = "hub"
FEWEST, MOST = 2, 30         # 一个专题放几篇
EVERY = (0, 30, 60, 90)      # 多少天看一次，0 是不提醒


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def articles(product_id: str) -> list[dict[str, Any]]:
    """能放进专题的：发在自己官网上的文章，新的在前，同一个网址只留最近一条。专题自己不算。"""
    ours, found = set(config(product_id)["domains"]), {}
    for r in col("publish_records").find(standing({"product_id": product_id})).sort("published_at", -1):
        url, content = r.get("published_url") or "", r.get("content") or {}
        direct = PLATFORMS.get(r.get("platform") or "")
        if content.get("title") and "items" not in content and ((direct and direct.takes_links) or main_site(url) in ours):
            found.setdefault(url, {"record_id": r["record_id"], "url": url, "title": content["title"], "summary": content.get("summary") or "", "published_at": r["published_at"]})
    return list(found.values())


def gone(items: list[dict[str, Any]]) -> list[str]:
    """专题里哪几篇已经撤下、或者登记删掉了，返回标题。"""
    left = {r["record_id"] for r in col("publish_records").find(standing({"record_id": {"$in": [x["record_id"] for x in items]}}), {"record_id": 1})}
    return [x["title"] for x in items if x["record_id"] not in left]


def _sources(product_id: str, text: str, known: list[str]) -> list[dict[str, Any]]:
    """开头里写到的数字是哪几条事实里的。文章的标题和摘要已经审过，里面的数字可以直接用。"""
    known, used, left = list(known), [], number_problems(text, known)
    for f in (f for f in usable_facts(product_id) if left and not f.get("conflict_flag")):
        if len(now := number_problems(text, [*known, f["fact"]])) < len(left):
            known.append(f["fact"])
            used.append(f)
            left = now
            if not left:
                break
    return used


def _checked(product_id: str, new: dict[str, Any]) -> dict[str, Any]:
    """检查填的内容，返回要存的字段。"""
    from .generator import rivals  # generator 会用到发布以外的很多东西，用到时再取
    text = {"title": new["title"].strip(), "summary": new["summary"].strip(), "body_paragraphs": [p.strip() for p in new["body_paragraphs"] if p.strip()]}
    if not text["title"] or not text["body_paragraphs"]:
        raise BadInput("标题和开头都要写")
    if new["every"] not in EVERY:
        raise BadInput("多久看一次只能选 30、60、90 天，或者不提醒")
    ids = list(dict.fromkeys(new["record_ids"]))
    if not FEWEST <= len(ids) <= MOST:
        raise BadInput(f"一个专题放 {FEWEST} 到 {MOST} 篇文章")
    have = {a["record_id"]: a for a in articles(product_id)}
    if set(ids) - set(have):
        raise BadInput("选的文章里有官网上没有的，刷新后重新选")
    items = [{k: have[i][k] for k in ("record_id", "url", "title", "summary")} for i in ids]
    known = [f"{x['title']} {x['summary']}" for x in items]
    said = "\n".join([text["title"], text["summary"], *text["body_paragraphs"]])
    facts = _sources(product_id, said, known)
    allowed = [*facts, {"fact_id": "items", "fact": "\n".join(known)}]
    ok, why = verify_draft({**text, "entity": product_name(product_id), "used_fact_ids": [f["fact_id"] for f in allowed]}, allowed,
                           rivals=rivals(product_id), avoid=voice_of(product_id)["avoid"])
    if not ok:
        raise EditRejected("没有保存：" + "；".join(why))
    return {**text, "items": items, "used_fact_ids": [f["fact_id"] for f in facts], "source_urls": sorted({f["source_url"] for f in facts if f.get("source_url")}),
            "tips": tips(said, facts)}


def create(product_id: str, new: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    doc = {"draft_id": f"hub-{uuid.uuid4().hex[:8]}", "kind": HUB, "product_id": product_id, "entity": product_name(product_id), "question_id": None, "gap_id": None,
           "status": "approved", **_checked(product_id, new), **UNREVIEWED, "every": new["every"], "checked_at": _now(),
           "created_at": _now(), "created_by": user["username"]}
    col("content_drafts").insert_one(doc)
    audit("hub_saved", actor=user, target=doc["draft_id"], detail={"rev": 1, "items": len(doc["items"])})
    return doc


def update(hub: dict[str, Any], rev: int, new: dict[str, Any], user: dict[str, Any]) -> int:
    """改专题，返回现在是第几版。文字或文章变了要重新审；只改多久看一次的不用。"""
    text = _checked(hub["product_id"], new)
    same = all(text[k] == hub[k] for k in (*FIELDS, "items"))
    more = {} if same else {**text, **UNREVIEWED, "rev": rev + 1, "edited_by": user["username"], "edited_at": _now()}
    if not col("content_drafts").update_one(version_of(hub["draft_id"], rev), {"$set": {**more, "every": new["every"], "checked_at": _now()}}).matched_count:
        raise ReviewError("内容刚被别人改过，请刷新后再改")
    audit("hub_saved", actor=user, target=hub["draft_id"], detail={"rev": more.get("rev", rev), "items": len(text["items"]), "every": new["every"]})
    return more.get("rev", rev)


def seen(hub: dict[str, Any], user: dict[str, Any]) -> None:
    """看过了，不用改。从现在重新算日子。"""
    col("content_drafts").update_one({"draft_id": hub["draft_id"]}, {"$set": {"checked_at": _now()}})
    audit("hub_checked", actor=user, target=hub["draft_id"])


def _due(hub: dict[str, Any], now: datetime) -> bool:
    return bool(hub["every"]) and _utc(hub["checked_at"]) + timedelta(days=hub["every"]) <= now


def board(product_id: str) -> dict[str, Any]:
    ours = articles(product_id)
    hubs = []
    for h in col("content_drafts").find(live({"product_id": product_id, "kind": HUB})).sort("created_at", -1):
        inside, at = {x["record_id"] for x in h["items"]}, _utc(h["checked_at"])
        fresh = [a["title"] for a in ours if a["record_id"] not in inside and _utc(a["published_at"]) > at]
        lost = gone(h["items"])
        sent = [{"url": r["published_url"], "rev": r["rev"]} for r in col("publish_records").find(standing({"draft_id": h["draft_id"]})).sort("published_at", 1)]
        hubs.append({**{k: h.get(k) for k in ("draft_id", *FIELDS, "items", "every", "rev")}, "checked_at": at, "block": publish_block(h), "published": sent, "due": _due(h, _now()),
                     "news": [f"上次看过以后，官网又发了 {len(fresh)} 篇没放进来的：{'、'.join(fresh[:5])}"] * bool(fresh) + [f"有 {len(lost)} 篇撤下了或者登记删掉了：{'、'.join(lost[:5])}"] * bool(lost)})
    return {"hubs": hubs, "articles": ours, "fewest": FEWEST, "most": MOST}


def remind(now: datetime, day: str, who: dict[str, Any]) -> None:
    """到日子的专题各建一条任务。上一条还没做完就不再建。"""
    from ..work import tasks
    for h in col("content_drafts").find(live({"kind": HUB, "every": {"$gt": 0}})):
        if not _due(h, now) or not col("products").find_one(live({"product_id": h["product_id"]})):
            continue
        if h.get("task_id") and col("tasks").find_one(live({"task_id": h["task_id"], "status": {"$in": tasks.OPEN}})):
            continue
        made = tasks.create(h["product_id"], {"title": f"看一看专题：{h['title']}"[:200], "kind": "page", "due": day,
                                              "note": "到「优化 › 专题」看有没有新文章要放进来。不用改就点「看过了，不用改」"}, who)
        col("content_drafts").update_one({"_id": h["_id"]}, {"$set": {"task_id": made["task_id"]}})
