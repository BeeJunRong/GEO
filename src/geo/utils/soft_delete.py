"""软删除 + 审计（docs/21 §4）。

软删：deleted_at 标记，delete_batch 标记同一次操作（级联删除的整批能一起恢复，见 trash.py）；读路径统一 live() 过滤（{"deleted_at": None} 同时匹配字段缺失的旧文档）。
审计：audit_logs 只增不删。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col


def live(query: dict[str, Any]) -> dict[str, Any]:
    """列表/查询统一过滤：排除软删文档（旧文档无该字段也视为未删）。"""
    if "deleted_at" in query:
        return query
    return {**query, "deleted_at": None}


def now() -> datetime:
    return datetime.now(timezone.utc)


def audit(action: str, actor: dict[str, Any] | None = None, target: str | None = None,
          detail: dict[str, Any] | None = None) -> None:
    entry = {
        "action": action,
        "actor": ({"user_id": actor.get("user_id"), "username": actor.get("username"),
                   "role": actor.get("role")} if actor else None),
        "target": target, "detail": detail or {}, "ts": now(),
    }
    col("audit_logs").insert_one(entry)


def soft_delete(collection: str, query: dict[str, Any], actor: dict[str, Any] | None = None,
                action: str | None = None, target: str | None = None,
                detail: dict[str, Any] | None = None, batch: str | None = None) -> int:
    """标记删除（幂等：只动未删文档）。返回标记数。"""
    res = col(collection).update_many(live(query), {"$set": {
        "deleted_at": now(), "delete_batch": batch or uuid.uuid4().hex,
        "deleted_by": (actor or {}).get("username")}})
    audit(action or f"soft_delete:{collection}", actor=actor, target=target,
          detail={**(detail or {}), "marked": res.modified_count})
    return res.modified_count


def soft_delete_many(collections: list[str], query: dict[str, Any],
                     actor: dict[str, Any] | None = None, action: str = "cascade_soft_delete",
                     target: str | None = None) -> dict[str, int]:
    """级联软删（产品删除）。"""
    batch = uuid.uuid4().hex
    return {name: soft_delete(name, query, actor=actor, action=f"{action}:{name}", target=target, batch=batch)
            for name in collections}


def purge(collection: str, query: dict[str, Any]) -> int:
    """物理删除（仅 admin + confirm，调用方负责鉴权）。"""
    res = col(collection).delete_many(query)
    audit(f"purge:{collection}", target=collection, detail={"removed": res.deleted_count})
    return res.deleted_count
