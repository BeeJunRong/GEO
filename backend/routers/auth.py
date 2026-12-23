"""认证路由：登录（失败限速）/登出/me + 用户管理（admin）。docs/21 §3。"""
from __future__ import annotations

import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from geo.auth.passwords import hash_password, verify_password
from geo.auth.sessions import _now, create_session, delete_session
from geo.db import col

from ..deps import ADMIN, ALL_ROLES, current_user, require_role

router = APIRouter(prefix="/auth", tags=["auth"])

_MAX_FAILS = 5
_WINDOW_S = 900
_fail_counts: dict[str, list[float]] = {}


def _limited(key: str) -> bool:
    now = time.time()
    hits = [t for t in _fail_counts.get(key, []) if now - t < _WINDOW_S]
    _fail_counts[key] = hits
    return len(hits) >= _MAX_FAILS


def _record_fail(key: str) -> None:
    _fail_counts.setdefault(key, []).append(time.time())


class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/login")
def post_login(body: LoginIn, request: Request) -> dict[str, Any]:
    ip = request.client.host if request.client else "?"
    key = f"{ip}:{body.username}"
    if _limited(key):
        from geo.utils.soft_delete import audit
        audit("login_rate_limited", target=body.username, detail={"ip": ip})
        raise HTTPException(status_code=429, detail="失败次数过多，请稍后再试")
    from geo.utils.soft_delete import live
    user = col("users").find_one(live({"username": body.username}))
    if not user or not verify_password(body.password, user.get("password_hash", "")):
        _record_fail(key)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token = create_session(user)
    _fail_counts.pop(key, None)
    return {"token": token, "username": user["username"], "role": user.get("role", "client")}


@router.post("/logout")
def post_logout(request: Request) -> dict[str, Any]:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        delete_session(header[7:])
    return {"ok": True}


@router.get("/me")
def get_me(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    return user


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "client"
    products: list[str] | None = None


@router.get("/users")
def list_users(user: dict[str, Any] = Depends(require_role(ADMIN))) -> list[dict[str, Any]]:
    out = []
    from geo.utils.soft_delete import live
    for u in col("users").find(live({}), {"_id": 0}):
        u.pop("password_hash", None)
        out.append(u)
    return out


@router.post("/users")
def create_user(body: UserIn, user: dict[str, Any] = Depends(require_role(ADMIN))) -> dict[str, Any]:
    if body.role not in ALL_ROLES:
        raise HTTPException(status_code=422, detail=f"role 需为 {'/'.join(ALL_ROLES)}")
    from geo.utils.soft_delete import live
    if col("users").find_one(live({"username": body.username})):
        raise HTTPException(status_code=409, detail="用户名已存在")
    doc = {"user_id": f"u-{secrets.token_hex(4)}", "username": body.username,
           "password_hash": hash_password(body.password), "role": body.role,
           "products": body.products or [], "created_at": _now()}
    col("users").insert_one(doc)
    doc.pop("password_hash")
    doc.pop("_id", None)
    doc["created_at"] = str(doc["created_at"])
    return doc
