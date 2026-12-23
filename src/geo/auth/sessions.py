"""会话：随机令牌+过期，存 Mongo sessions（token 只存 sha256；docs/21 §3）。"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import col

TTL = timedelta(hours=12)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    # BSON 存取丢 tzinfo：读回是 naive UTC，比较前补回
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def create_session(user: dict[str, Any]) -> str:
    token = secrets.token_urlsafe(32)
    col("sessions").insert_one({
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "user_id": user["user_id"],
        "role": user.get("role", "client"),
        "created_at": _now(),
        "expires_at": _now() + TTL,
    })
    return token


def get_session(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    doc = col("sessions").find_one({"token_hash": hashlib.sha256(token.encode()).hexdigest()})
    if not doc or _as_utc(doc["expires_at"]) < _now():
        return None
    from ..utils.soft_delete import live
    user = col("users").find_one(live({"user_id": doc["user_id"]}))
    if not user:
        return None
    return {"user_id": user["user_id"], "username": user.get("username"),
            "role": user.get("role", doc["role"]), "products": user.get("products") or [],
            "session_id": str(doc["_id"])}


def delete_session(token: str) -> None:
    col("sessions").delete_one({"token_hash": hashlib.sha256(token.encode()).hexdigest()})


def ensure_admin(username: str, password: str) -> bool:
    """按 .env ADMIN_* 首启引导 admin；已存在则跳过。返回是否新建。"""
    if not username or not password:
        return False
    from ..utils.soft_delete import live
    if col("users").find_one(live({"username": username})):
        return False
    from .passwords import hash_password
    col("users").insert_one({
        "user_id": f"u-{secrets.token_hex(4)}", "username": username,
        "password_hash": hash_password(password), "role": "admin",
        "created_at": _now(),
    })
    return True
