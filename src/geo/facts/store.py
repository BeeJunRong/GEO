"""品牌事实库存储（M2）：录入幂等、冲突标记、可追溯。

docs/06：人工录入为主；source_url/collected_at 必填；fact_id 唯一。
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col

FACT_TYPES = {"spec", "price", "feature", "claim"}
_NUM = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return set(_NUM.findall(text or ""))


def add_fact(entity: str, fact: str, fact_type: str, source_url: str,
             input_mode: str = "manual", collected_at: Any = None,
             *, product_id: str) -> dict[str, Any]:
    """录入待确认事实卡。幂等：同 entity+fact 不重复；冲突：同 entity+fact_type 数字集不相交则标记。"""
    if fact_type not in FACT_TYPES:
        raise ValueError(f"fact_type 必须∈{sorted(FACT_TYPES)}，收到 {fact_type}")
    if not source_url or not source_url.strip():
        raise ValueError("source_url 必填（可追溯铁律）")
    if not fact or not fact.strip():
        raise ValueError("fact 非空")
    coll = col("brand_facts")
    existing = coll.find_one(live({"entity": entity, "fact": fact, "product_id": product_id}))  # 删掉的可以重新录
    if existing:
        return existing  # 幂等
    conflict = False
    fn = _numbers(fact)
    for other in coll.find(live({"entity": entity, "fact_type": fact_type, "product_id": product_id})):
        if other["fact"] == fact:
            continue
        on = _numbers(other["fact"])
        if on and fn and not (on & fn):
            conflict = True
    doc = {
        "fact_id": f"f-{uuid.uuid4().hex[:8]}",
        "entity": entity,
        "fact": fact,
        "fact_type": fact_type,
        "source_url": source_url,
        "collected_at": collected_at or datetime.now(timezone.utc),
        "conflict_flag": conflict,
        "input_mode": input_mode, "product_id": product_id,
        "confirmed": False,
        "created_at": datetime.now(timezone.utc),
    }
    coll.insert_one(doc)
    return doc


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