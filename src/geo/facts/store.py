"""品牌事实库存储（M2）：录入幂等、冲突标记、可追溯。

docs/06：人工录入为主；source_url/collected_at 必填；fact_id 唯一。
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.soft_delete import audit, now

FACT_TYPES = {"spec", "price", "feature", "claim"}
_NUM = re.compile(r"\d+(?:\.\d+)?")


class DuplicateFact(ValueError):
    """改成了和另一条一样的内容。"""


def _numbers(text: str) -> set[str]:
    return set(_NUM.findall(text or ""))


def _check(fact: str, fact_type: str, source_url: str) -> None:
    if fact_type not in FACT_TYPES:
        raise ValueError(f"事实类型只能是 {sorted(FACT_TYPES)}，收到 {fact_type}")
    if not source_url or not source_url.strip():
        raise ValueError("来源不能为空")
    if not fact or not fact.strip():
        raise ValueError("事实内容不能为空")


def _conflicts(entity: str, fact: str, fact_type: str, product_id: str, skip_id: str | None = None) -> bool:
    """同实体、同类型的事实里，有没有数字完全对不上的。"""
    fn = _numbers(fact)
    for other in col("brand_facts").find(live({"entity": entity, "fact_type": fact_type, "product_id": product_id})):
        if other["fact"] == fact or other.get("fact_id") == skip_id:
            continue
        on = _numbers(other["fact"])
        if on and fn and not (on & fn):
            return True
    return False


def add_fact(entity: str, fact: str, fact_type: str, source_url: str,
             input_mode: str = "manual", collected_at: Any = None,
             *, product_id: str) -> dict[str, Any]:
    """录入事实卡。幂等：同 entity+fact 不重复。冲突：同 entity+fact_type 数字集不相交则标记。"""
    _check(fact, fact_type, source_url)
    coll = col("brand_facts")
    existing = coll.find_one(live({"entity": entity, "fact": fact, "product_id": product_id}))  # 删掉的可以重新录
    if existing:
        return existing  # 幂等
    doc = {
        "fact_id": f"f-{uuid.uuid4().hex[:8]}",
        "entity": entity,
        "fact": fact,
        "fact_type": fact_type,
        "source_url": source_url,
        "collected_at": collected_at or datetime.now(timezone.utc),
        "conflict_flag": _conflicts(entity, fact, fact_type, product_id),
        "input_mode": input_mode, "product_id": product_id,
        "created_at": datetime.now(timezone.utc),
    }
    coll.insert_one(doc)
    return doc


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
    scope = {"entity": old.get("entity"), "product_id": old.get("product_id")}
    if coll.find_one(live({**scope, "fact": new["fact"], "fact_id": {"$ne": fact_id}})):
        raise DuplicateFact("已经有一条内容相同的事实")
    before = {k: v for k, v in old.items() if k != "_id"}
    col("fact_history").insert_one({
        "history_id": f"fh-{uuid.uuid4().hex[:8]}", "fact_id": fact_id, "product_id": old.get("product_id"),
        "at": now(), "by": actor["username"], "fact": before})
    coll.update_one({"fact_id": fact_id}, {"$set": {
        **changes, "confirmed": True, "reviewed": _reviewed(actor, "edited"),
        "conflict_flag": _conflicts(fact=new["fact"], fact_type=new["fact_type"], skip_id=fact_id, **scope)}})
    audit("fact_edited", actor=actor, target=fact_id, detail={"fields": sorted(changes)})
    return coll.find_one({"fact_id": fact_id})


def keep_fact(fact_id: str, actor: dict[str, Any]) -> dict[str, Any]:
    """人看过、确定留下。看过就不用再确认一遍，也不再标冲突。"""
    coll = col("brand_facts")
    res = coll.update_one(live({"fact_id": fact_id}), {"$set": {
        "confirmed": True, "conflict_flag": False, "reviewed": _reviewed(actor, "keep")}})
    if not res.matched_count:
        raise KeyError(fact_id)
    audit("fact_reviewed", actor=actor, target=fact_id)
    return coll.find_one({"fact_id": fact_id})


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
    """裁决冲突：keep_id 为权威，fact_id 标记已解决。"""
    coll = col("brand_facts")
    coll.update_one({"fact_id": keep_id}, {"$set": {"conflict_flag": False}})
    coll.update_one({"fact_id": fact_id}, {"$set": {"conflict_flag": False, "resolved_by": keep_id}})