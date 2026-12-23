"""B5 审计测试：删除/事实确认/登录限速均写 audit_logs（只增）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _admin_token(client: TestClient) -> str:
    col("users").update_one({"username": "admin"},
                            {"$set": {"password_hash": hash_password("test-admin-pw")}})
    r = client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"})
    return r.json()["token"]


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_audit_delete_question(client: TestClient) -> None:
    t = _admin_token(client)
    col("questions").insert_one({"question_id": "q-aud1", "text": "审计?",
                                 "question_set_version": "formal"})
    assert client.delete("/api/questions/q-aud1", headers=_h(t)).json() == {"ok": True}
    e = col("audit_logs").find_one({"action": "delete_question", "target": "q-aud1"})
    assert e and e["actor"]["username"] == "admin"
    assert e["detail"]["marked"] == 1


def test_audit_fact_confirmed(client: TestClient) -> None:
    col("users").insert_one({"user_id": "u-rev-a", "username": "rev-a",
                             "password_hash": hash_password("pw"), "role": "fact_reviewer",
                             "products": ["p-xl"]})
    r = client.post("/api/auth/login", json={"username": "rev-a", "password": "pw"})
    t = r.json()["token"]
    col("products").insert_one({"product_id": "p-xl", "name": "星澜"})
    col("brand_facts").insert_one({"fact_id": "f-aud1", "entity": "星澜", "fact": "精华容量 30ml", "fact_type": "spec",
                                   "source_url": "https://example.com/a", "product_id": "p-xl", "confirmed": False})
    assert client.post("/api/facts/f-aud1/confirm", headers=_h(t)).status_code == 200
    e = col("audit_logs").find_one({"action": "fact_confirmed", "target": "f-aud1"})
    assert e and e["actor"]["role"] == "fact_reviewer"


def test_audit_login_rate_limited(client: TestClient) -> None:
    col("users").insert_one({"user_id": "u-rl-a", "username": "rl-a",
                             "password_hash": hash_password("real-pw"), "role": "client",
                             "products": []})
    for _ in range(5):
        assert client.post("/api/auth/login",
                           json={"username": "rl-a", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login",
                       json={"username": "rl-a", "password": "wrong"}).status_code == 429
    e = col("audit_logs").find_one({"action": "login_rate_limited", "target": "rl-a"})
    assert e and "ip" in e["detail"]
