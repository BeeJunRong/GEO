"""认证路由：登录（失败限速）/登出/me。账号管理在 settings.py。docs/21 §3。"""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from geo.auth.passwords import verify_password
from geo.auth.sessions import create_session, delete_session
from geo.db import col
from geo.utils.soft_delete import live

from ..deps import current_user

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
