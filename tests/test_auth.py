"""B1 认证测试：口令哈希 / 会话 / 登录限速 / 401（mongomock，不连真实库）。"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from backend import deps
from backend.routers import auth as auth_mod
from backend.routers.auth import LoginIn, get_me, post_login, post_logout
from geo.auth import sessions
from geo.auth.passwords import hash_password, verify_password
from geo.db import col


class _Client:
    def __init__(self, host: str) -> None:
        self.host = host


class _Req:
    def __init__(self, token: str = "", host: str = "10.9.9.9") -> None:
        self.client = _Client(host)
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}


@pytest.fixture(autouse=True)
def _clear_fails():
    auth_mod._fail_counts.clear()
    yield
    auth_mod._fail_counts.clear()


def test_password_hash_roundtrip() -> None:
    stored = hash_password("s3cret!")
    assert stored.startswith("pbkdf2$200000$")
    assert verify_password("s3cret!", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("x", "garbage")
    assert hash_password("a") != hash_password("a")  # 随机盐


def test_ensure_admin_bootstrap_once() -> None:
    assert sessions.ensure_admin("bootstrap-admin", "pw-admin") is True
    assert sessions.ensure_admin("bootstrap-admin", "other") is False
    assert col("users").count_documents({"username": "bootstrap-admin"}) == 1
    assert sessions.ensure_admin("", "") is False


def test_bootstrapped_admin_can_login() -> None:
    result = post_login(LoginIn.model_validate({"username": "admin", "password": "pw-admin"}), _Req())
    assert result["username"] == "admin"
    assert result["role"] == "admin"


def test_session_lifecycle() -> None:
    sessions.ensure_admin("alice", "pw-alice")
    token = sessions.create_session(col("users").find_one({"username": "alice"}))
    got = sessions.get_session(token)
    assert got and got["username"] == "alice" and got["role"] == "admin"
    assert col("sessions").find_one({"token_hash": None}) is None  # 明文令牌不落库
    sessions.delete_session(token)
    assert sessions.get_session(token) is None
    assert sessions.get_session("") is None


def test_session_expiry() -> None:
    sessions.ensure_admin("bob", "pw-bob")
    token = sessions.create_session(col("users").find_one({"username": "bob"}))
    col("sessions").update_one(
        {"token_hash": hashlib.sha256(token.encode()).hexdigest()},
        {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}},
    )
    assert sessions.get_session(token) is None


def test_login_me_logout_flow() -> None:
    sessions.ensure_admin("carol", "pw-carol")
    r = post_login(LoginIn(username="carol", password="pw-carol"), _Req())
    assert set(r) == {"token", "username", "role"}
    me = get_me(sessions.get_session(r["token"]))
    assert me["username"] == "carol"
    post_logout(_Req(r["token"]))
    assert sessions.get_session(r["token"]) is None
    with pytest.raises(HTTPException) as ei:
        deps.current_user(_Req(r["token"]))
    assert ei.value.status_code == 401


def test_login_bad_creds_401() -> None:
    sessions.ensure_admin("dave", "pw-dave")
    for body in (LoginIn(username="dave", password="nope"),
                 LoginIn(username="ghost", password="x")):
        with pytest.raises(HTTPException) as ei:
            post_login(body, _Req())
        assert ei.value.status_code == 401


def test_login_rate_limit() -> None:
    sessions.ensure_admin("erin", "pw-erin")
    for _ in range(auth_mod._MAX_FAILS):
        with pytest.raises(HTTPException):
            post_login(LoginIn(username="erin", password="bad"), _Req())
    with pytest.raises(HTTPException) as ei:  # 超限后连正确口令也拒
        post_login(LoginIn(username="erin", password="pw-erin"), _Req())
    assert ei.value.status_code == 429
    # 限速按 IP+用户名：另一用户不受影响
    col("users").insert_one({"user_id": "u-frank", "username": "frank", "role": "admin", "password_hash": hash_password("pw-frank")})
    assert post_login(LoginIn(username="frank", password="pw-frank"), _Req())["role"] == "admin"
    # 键含 IP：同用户换 IP 可继续
    assert post_login(LoginIn(username="erin", password="pw-erin"), _Req(host="10.8.8.8"))["username"] == "erin"
