"""对外接口的钥匙：给客户或自己别的系统取数用。只能读，只能看一个品牌。docs/31 §6.4。库里只存哈希。"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from pymongo import ReturnDocument

from ..db import col
from ..utils.soft_delete import audit, live

PER_MINUTE = 60


class TooMany(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add(product_id: str, name: str, user: dict[str, Any]) -> dict[str, str]:
    token = "geo-open-" + secrets.token_urlsafe(32)
    doc = {"key_id": f"ok-{uuid.uuid4().hex[:8]}", "product_id": product_id, "name": name, "token_hash": _hash(token), "created_by": user.get("username"),
           "created_at": _now(), "stopped_at": None, "last_used": None, "minute": "", "used": 0}
    col("open_keys").insert_one(doc)
    audit("open_key_added", actor=user, target=doc["key_id"], detail={"product_id": product_id, "name": name})
    return {"key_id": doc["key_id"], "token": token}


def stop(key_id: str, user: dict[str, Any]) -> bool:
    if not col("open_keys").update_one({"key_id": key_id, "stopped_at": None}, {"$set": {"stopped_at": _now()}}).modified_count:
        return False
    audit("open_key_stopped", actor=user, target=key_id)
    return True


def listing(product_id: str) -> list[dict[str, Any]]:
    return [{"key_id": k["key_id"], "name": k["name"], "created_by": k["created_by"], "last_used": str(k["last_used"]) if k["last_used"] else None}
            for k in col("open_keys").find(live({"product_id": product_id, "stopped_at": None})).sort("created_at", 1)]


def product_of(token: str) -> str | None:
    """这把钥匙能看哪个品牌。停用了、品牌删了，返回 None。用得太勤抛 TooMany。"""
    which = live({"token_hash": _hash(token), "stopped_at": None})
    minute = f"{_now():%Y-%m-%d %H:%M}"
    if not token or not col("open_keys").find_one(which):
        return None
    col("open_keys").update_one({**which, "minute": {"$ne": minute}}, {"$set": {"minute": minute, "used": 0}})
    key = col("open_keys").find_one_and_update(which, {"$inc": {"used": 1}, "$set": {"last_used": _now()}}, return_document=ReturnDocument.AFTER)
    if not key or not col("products").find_one(live({"product_id": key["product_id"]})):
        return None
    if key["used"] > PER_MINUTE:
        raise TooMany(f"每分钟最多 {PER_MINUTE} 次")
    return key["product_id"]
