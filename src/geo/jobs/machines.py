"""采集机：一台有浏览器、已经登录好的电脑，替服务器去网页上问。docs/31 §5.2。

采集机只用接口领问题、交回答，不连数据库；登录状态不离开那台电脑。每台一把钥匙，库里只存哈希，停用后马上不能用。
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..collector.platforms import AUTO, WEB, channel_of
from ..db import col
from ..utils.soft_delete import audit

PLATFORMS = tuple(p for p in AUTO if channel_of(p) == WEB)
OFFLINE_AFTER = timedelta(minutes=3)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add(name: str, user: dict[str, Any]) -> dict[str, Any]:
    token = "geo-machine-" + secrets.token_urlsafe(32)
    doc = {"machine_id": f"mc-{uuid.uuid4().hex[:8]}", "name": name, "token_hash": _hash(token), "platforms": list(PLATFORMS),
           "created_by": user.get("username"), "created_at": _now(), "last_seen": None, "stopped_at": None}
    col("machines").insert_one(doc)
    audit("machine_added", actor=user, target=doc["machine_id"], detail={"name": name})
    return {"machine_id": doc["machine_id"], "token": token}


def stop(machine_id: str, user: dict[str, Any]) -> bool:
    if not col("machines").update_one({"machine_id": machine_id, "stopped_at": None}, {"$set": {"stopped_at": _now()}}).modified_count:
        return False
    audit("machine_stopped", actor=user, target=machine_id)
    return True


def by_token(token: str) -> dict[str, Any] | None:
    return col("machines").find_one({"token_hash": _hash(token), "stopped_at": None}) if token else None


def online(m: dict[str, Any]) -> bool:
    return bool(m["last_seen"]) and _now() - m["last_seen"].replace(tzinfo=timezone.utc) < OFFLINE_AFTER


def serving(platform: str) -> list[dict[str, Any]]:
    """登记过、没有停用、能采这个平台的。有的话，执行进程就不自己开浏览器了。"""
    return list(col("machines").find({"platforms": platform, "stopped_at": None}))


def listing() -> list[dict[str, Any]]:
    return [{"machine_id": m["machine_id"], "name": m["name"], "created_by": m["created_by"], "online": online(m), "last_seen": str(m["last_seen"]) if m["last_seen"] else None}
            for m in col("machines").find({"stopped_at": None}).sort("created_at", 1)]
