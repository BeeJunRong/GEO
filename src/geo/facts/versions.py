"""事实库的固定版本：把当时的内容整份存下来，标注和考试都对着同一版。存好的版本不再改。"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live, now
from . import triples
from .store import usable_facts

_NEWEST = [("created_at", -1), ("_id", -1)]
# 这几项变了才算事实变了；改来源、点「已审」不算
CONTENT = ("entity", "fact", "fact_type", "products", "product_list_complete")


def content(fact: dict[str, Any] | None) -> tuple | None:
    """用来比较两份事实是否一样；没有这条事实时返回 None。自动拆的三元组跟着原文走，人改过的才另算。"""
    if not fact:
        return None
    return (*(fact.get(k) or None for k in CONTENT), fact.get("triples") if fact.get("triples_edited") else None)


def fingerprint(fact: dict[str, Any] | None) -> str:
    return hashlib.sha1(json.dumps(content(fact), ensure_ascii=False, default=str).encode()).hexdigest()[:12]


def fact_marks(facts: list[dict[str, Any]]) -> dict[str, str]:
    return {f["fact_id"]: fingerprint(f) for f in facts if f.get("fact_id")}


def create_version(product_id: str, actor: dict[str, Any]) -> dict[str, Any]:
    """存一个固定版本。没确认的、裁决后不用的不存。内容和最近一版相同时直接用那一版。"""
    triples.fill(product_id)
    facts = [{k: v for k, v in f.items() if k not in ("_id", "deleted_at")}
             for f in sorted(usable_facts(product_id, expired=True), key=lambda f: f["fact_id"])]
    if not facts:
        raise ValueError("还没有已确认的事实，不能固定版本")
    sha = hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    info = {"count": len(facts), "unreviewed": sum(not f.get("reviewed") for f in facts)}
    last = next(iter(list_versions(product_id)), None)
    if last and last["sha256"] == sha:
        return {**info, "version_id": last["version_id"], "reused": True}
    version_id = f"fv-{uuid.uuid4().hex[:8]}"
    for f in facts:
        f["as_of"] = triples.today().isoformat()  # 考试只拿得到事实清单：题目没有日期时，有效期按这一天算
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
