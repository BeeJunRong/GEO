"""事实库的固定版本：把当时的内容整份存下来，标注和考试都对着同一版。存好的版本不再改。"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live, now

_NEWEST = [("created_at", -1), ("_id", -1)]
# 这几项变了才算事实变了；改来源、点「已审」不算
CONTENT = ("entity", "fact", "fact_type", "products", "product_list_complete")


def content(fact: dict[str, Any] | None) -> tuple | None:
    """用来比较两份事实是否一样；没有这条事实时返回 None。"""
    return tuple(fact.get(k) or None for k in CONTENT) if fact else None


def create_version(product_id: str, actor: dict[str, Any]) -> dict[str, Any]:
    """存一个固定版本。没确认的不存。内容和最近一版相同时直接用那一版。"""
    facts = list(col("brand_facts").find(live({"product_id": product_id, "confirmed": {"$ne": False}}),
                                         {"_id": 0, "deleted_at": 0}).sort("fact_id", 1))
    if not facts:
        raise ValueError("还没有已确认的事实，不能固定版本")
    sha = hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    info = {"count": len(facts), "unreviewed": sum(not f.get("reviewed") for f in facts)}
    last = next(iter(list_versions(product_id)), None)
    if last and last["sha256"] == sha:
        return {**info, "version_id": last["version_id"], "reused": True}
    version_id = f"fv-{uuid.uuid4().hex[:8]}"
    col("fact_versions").insert_one({
        "version_id": version_id, "product_id": product_id, "created_at": now(), "created_by": actor["username"],
        "count": len(facts), "sha256": sha, "facts": facts})
    audit("fact_version_created", actor=actor, target=version_id, detail={"product_id": product_id, **info})
    return {**info, "version_id": version_id, "reused": False}


def list_versions(product_id: str) -> list[dict[str, Any]]:
    """新的在前，不带事实内容。"""
    return list(col("fact_versions").find(live({"product_id": product_id}), {"_id": 0, "facts": 0}).sort(_NEWEST))


def get_version(version_id: str) -> dict[str, Any] | None:
    return col("fact_versions").find_one(live({"version_id": version_id}), {"_id": 0})
