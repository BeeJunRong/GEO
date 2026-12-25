"""浏览器助手的钥匙：装在发文的人自己的 Chrome 里，只能领自己品牌的备稿、填回网址。docs/29 §13。

一把钥匙跟着一个人，这个人的角色、品牌变了，马上跟着变。库里只存哈希，30 天过期。
"""
from __future__ import annotations

import hashlib
import io
import secrets
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live

TTL = timedelta(days=30)
ROLES = ("admin", "editor")  # 和「优化 › 发布」里能发稿的一样
FOLDER = Path(__file__).resolve().parents[3] / "tools" / "browser-helper"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add(name: str, user: dict[str, Any]) -> dict[str, str]:
    token = "geo-helper-" + secrets.token_urlsafe(32)
    doc = {"helper_id": f"hp-{uuid.uuid4().hex[:8]}", "name": name, "user_id": user["user_id"], "token_hash": _hash(token),
           "created_at": _now(), "expires_at": _now() + TTL, "last_used": None, "stopped_at": None}
    col("helpers").insert_one(doc)
    audit("helper_added", actor=user, target=doc["helper_id"], detail={"name": name})
    return {"helper_id": doc["helper_id"], "token": token}


def _on() -> dict[str, Any]:
    return {"stopped_at": None, "expires_at": {"$gt": _now()}}


def stop(helper_id: str, user: dict[str, Any]) -> bool:
    """只能停自己的；管理员谁的都能停。"""
    mine = {} if user["role"] == "admin" else {"user_id": user["user_id"]}
    if not col("helpers").update_one({"helper_id": helper_id, "stopped_at": None, **mine}, {"$set": {"stopped_at": _now()}}).modified_count:
        return False
    audit("helper_stopped", actor=user, target=helper_id)
    return True


def listing(user: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"helper_id": h["helper_id"], "name": h["name"], "expires_at": h["expires_at"], "last_used": h["last_used"]}
            for h in col("helpers").find({**_on(), "user_id": user["user_id"]}).sort("created_at", 1)]


def user_of(token: str) -> dict[str, Any] | None:
    """这把钥匙是谁的。停用、过期、账号删了、不再能发稿的，返回 None。"""
    key = col("helpers").find_one({**_on(), "token_hash": _hash(token)}) if token else None
    user = key and col("users").find_one(live({"user_id": key["user_id"]}))
    if not user or user.get("role") not in ROLES:
        return None
    col("helpers").update_one({"helper_id": key["helper_id"]}, {"$set": {"last_used": _now()}})
    return {"user_id": user["user_id"], "username": user.get("username"), "role": user["role"], "products": user.get("products") or []}


def package() -> bytes:
    """扩展打成一个压缩包，解开就能在 Chrome 里加载。"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(FOLDER.iterdir()):
            if p.is_file():
                z.write(p, f"geo-browser-helper/{p.name}")
    return out.getvalue()
