"""品牌事实库存储（M2）：录入幂等、冲突标记、可追溯。

docs/06：人工录入为主；source_url/collected_at 必填；fact_id 唯一。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

from ..db import col
from ..scoring.claims import CONTRADICTED, judge_claim
from ..utils.soft_delete import audit, now
from .triples import check, fill, in_force, split

FACT_TYPES = {"spec", "price", "feature", "claim"}


class DuplicateFact(ValueError):
    """改成了和另一条一样的内容。"""


def _check(fact: str, fact_type: str, source_url: str) -> None:
    if fact_type not in FACT_TYPES:
        raise ValueError(f"事实类型只能是 {sorted(FACT_TYPES)}，收到 {fact_type}")
    if not source_url or not source_url.strip():
        raise ValueError("来源不能为空")
    if not fact or not fact.strip():
        raise ValueError("事实内容不能为空")


def conflicts(fact: dict[str, Any], others: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """同一个品牌现在能用的事实里，和这条对不上的。others 不传就现查。不看 entity：品牌改过名，旧事实里还是旧名。

    和打分用同一套规则：把这条当成一句说法去核对，判成矛盾的就是冲突。两个产品的价格不一样，不算。
    """
    if others is None:
        others = usable_facts(fact.get("product_id"))
    rest = [o for o in others if o["fact_id"] != fact["fact_id"] and o["fact"] != fact["fact"]]
    names, found = [fact["entity"], *{o["entity"] for o in rest}], []
    while (v := judge_claim(fact["fact"], "", rest, names)).verdict == CONTRADICTED:  # 一次只说出一条
        found += [o for o in rest if o["fact_id"] == v.fact_id]
        rest = [o for o in rest if o["fact_id"] != v.fact_id]
    return found


def add_fact(entity: str, fact: str, fact_type: str, source_url: str,
             input_mode: str = "manual", collected_at: Any = None,
             *, product_id: str) -> dict[str, Any]:
    """录入事实卡。同一个产品里内容相同的不重复录，返回原来那条并带 reused；和已有的对不上，标冲突。"""
    _check(fact, fact_type, source_url)
    coll = col("brand_facts")
    existing = coll.find_one(live({"fact": fact, "product_id": product_id}))  # 删掉的可以重新录
    if existing:
        return {**existing, "reused": True}
    doc = {
        "fact_id": f"f-{uuid.uuid4().hex[:8]}",
        "entity": entity,
        "fact": fact,
        "fact_type": fact_type,
        "source_url": source_url,
        "collected_at": collected_at or datetime.now(timezone.utc),
        "input_mode": input_mode, "product_id": product_id,
        "created_at": datetime.now(timezone.utc),
    }
    doc["triples"] = split(doc)
    doc["conflict_flag"] = bool(conflicts(doc))
    coll.insert_one(doc)
    return doc


def usable(fact: dict[str, Any]) -> bool:
    """人工确认过、冲突裁决后没被判为不对。早期录入的没有 confirmed 字段，页面上算已确认。"""
    return fact.get("confirmed") is not False and not fact.get("resolved_by")


def usable_facts(product_id: str, *, day: date | None = None, expired: bool = False, **only: Any) -> list[dict[str, Any]]:
    """能用的事实只从这里取：打分、固定版本、写内容、改一段、问答。

    默认不含过期的；打分和固定版本传 expired=True，留着才看得出「说的是旧情况」，由 judge_claim 逐项看日期。
    """
    facts = col("brand_facts").find(live({"product_id": product_id, **only}))
    return [f for f in facts if usable(f) and (expired or in_force(f, day))]


def update_fact(fact_id: str, changes: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    """改一条事实，旧内容先存进 fact_history。改的人已经看过内容，所以同时算审过。"""
    coll = col("brand_facts")
    old = coll.find_one(live({"fact_id": fact_id}))
    if not old:
        raise KeyError(fact_id)
    if "products" in changes:
        changes = {**changes, "products": [p.strip() for p in changes["products"] or [] if p.strip()]}
    # 页面每次把全部字段都交上来，只留真的改了的；清单没填过和填了空的一样
    changes = {k: v for k, v in changes.items() if v != old.get(k) and (v or old.get(k))}
    if not changes:
        return old
    new = {**old, **changes}
    _check(new["fact"], new["fact_type"], new["source_url"])
    if new.get("product_list_complete") and not new.get("products"):
        raise ValueError("标成完整的产品清单前，要先填清单里有哪些产品")
    pid = old.get("product_id")
    if coll.find_one(live({"product_id": pid, "fact": new["fact"], "fact_id": {"$ne": fact_id}})):
        raise DuplicateFact("已经有一条内容相同的事实")
    fields = sorted(changes)
    if not old.get("triples_edited"):
        changes["triples"] = split(new)
    elif "fact" in changes:  # 人改过的不能悄悄沿用
        changes["triples_stale"] = True
    if "fact" in changes:  # 裁决时判的「不对」针对旧原文
        changes["resolved_by"] = None
    _remember(old, actor)
    coll.update_one({"fact_id": fact_id}, {"$set": {
        **changes, "confirmed": True, "reviewed": _reviewed(actor, "edited"),
        "conflict_flag": bool(conflicts(new))}})
    audit("fact_edited", actor=actor, target=fact_id, detail={"fields": fields})
    return coll.find_one({"fact_id": fact_id})


def update_triples(fact_id: str, rows: list[dict[str, Any]] | None, actor: dict[str, Any]) -> dict[str, Any]:
    """人工改三元组，旧内容先存进 fact_history。rows 为 None 是不要人工改的，按原文重新拆。"""
    coll = col("brand_facts")
    old = coll.find_one(live({"fact_id": fact_id}))
    if not old:
        raise KeyError(fact_id)
    if old.get("confirmed") is False:
        raise ValueError("这条事实还没确认，先确认再改")
    new = split(old) if rows is None else check(rows)
    if new == old.get("triples", split(old)) and not old.get("triples_stale") and (rows is not None or not old.get("triples_edited")):
        return old
    _remember(old, actor)
    coll.update_one({"fact_id": fact_id}, {"$set": {
        "triples": new, "triples_stale": False,
        "triples_edited": None if rows is None else {"by": actor["username"], "at": now()}}})
    audit("fact_triples_edited", actor=actor, target=fact_id, detail={"count": len(new), "from_text": rows is None})
    return coll.find_one({"fact_id": fact_id})


def _remember(old: dict[str, Any], actor: dict[str, Any]) -> None:
    col("fact_history").insert_one({
        "history_id": f"fh-{uuid.uuid4().hex[:8]}", "fact_id": old["fact_id"], "product_id": old.get("product_id"),
        "at": now(), "by": actor["username"], "fact": {k: v for k, v in old.items() if k != "_id"}})


def keep_fact(fact_id: str, actor: dict[str, Any]) -> dict[str, Any]:
    """人看过、确定留下。看过就不用再确认一遍，也不再标冲突；以前裁决不用的，重新能用。"""
    coll = col("brand_facts")
    old = coll.find_one(live({"fact_id": fact_id}))
    if not old:
        raise KeyError(fact_id)
    unseen = old.get("confirmed") is False and not old.get("conflict_flag")  # 还没查过冲突，看的人不知道
    coll.update_one({"_id": old["_id"]}, {"$set": {
        "confirmed": True, "conflict_flag": unseen and bool(conflicts(old)), "resolved_by": None,
        "reviewed": _reviewed(actor, "keep")}})
    audit("fact_reviewed", actor=actor, target=fact_id)
    doc = coll.find_one({"fact_id": fact_id})
    fill(doc.get("product_id"))
    return coll.find_one({"fact_id": fact_id})


def confirm_facts(product_id: str, facts: list[dict[str, Any]], **fields: Any) -> int:
    """确认一批事实，逐条看和已经在用的有没有冲突：导入时还不能用，到这一步才查。返回确认了几条。"""
    in_use = usable_facts(product_id)
    for f in facts:
        change = {**fields, "confirmed": True}
        if f.get("confirmed") is False:
            change["conflict_flag"] = bool(conflicts(f, in_use))
            in_use.append(f)
        col("brand_facts").update_one({"_id": f["_id"], "fact": f["fact"]}, {"$set": change})
    fill(product_id)
    return len(facts)


def _reviewed(actor: dict[str, Any], decision: str) -> dict[str, Any]:
    return {"by": actor["username"], "at": now(), "kind": "human", "decision": decision}


def list_facts(entity: str | None = None) -> list[dict[str, Any]]:
    q = {"entity": entity} if entity else {}
    return list(col("brand_facts").find(live(q)))  # B5：软删事实不出库


def live(query: dict[str, Any]) -> dict[str, Any]:
    from ..utils.soft_delete import live as _live
    return _live(query)


def mark_conflict(fact_id: str) -> None:
    col("brand_facts").update_one({"fact_id": fact_id}, {"$set": {"conflict_flag": True}})


def resolve_conflict(fact_id: str, keep_id: str) -> None:
    """裁决冲突：keep_id 为权威，fact_id 标记已解决、以后不再用。"""
    coll = col("brand_facts")
    coll.update_one({"fact_id": keep_id}, {"$set": {"conflict_flag": False, "resolved_by": None}})
    coll.update_one({"fact_id": fact_id}, {"$set": {"conflict_flag": False, "resolved_by": keep_id}})