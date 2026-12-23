"""B4 隔离补漏：content/publish 按 product_id 过滤与删除限定。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col


@pytest.fixture()
def client():
    col("products").insert_many([{"product_id": p, "name": p} for p in ("p-alpha", "p-beta", "p-gamma", "p-huawei-phone")])
    with TestClient(app) as c:
        yield c


def _login(c: TestClient, username: str, password: str) -> dict[str, str]:
    t = c.post("/api/auth/login", json={"username": username, "password": password}).json()["token"]
    return {"Authorization": f"Bearer {t}"}


def test_content_product_isolation(client: TestClient) -> None:
    now = datetime.now(timezone.utc)
    col("content_drafts").insert_many([
        {"draft_id": "d-a", "product_id": "p-alpha", "created_at": now},
        {"draft_id": "d-b", "product_id": "p-beta", "created_at": now},
    ])
    col("pending_facts").insert_many([
        {"pending_id": "pf-a", "product_id": "p-alpha", "status": "pending"},
        {"pending_id": "pf-b", "product_id": "p-beta", "status": "pending"},
    ])
    col("publish_records").insert_many([
        {"record_id": "pub-a", "product_id": "p-alpha", "published_at": now},
        {"record_id": "pub-b", "product_id": "p-beta", "published_at": now},
    ])
    col("users").insert_one({"user_id": "u-ed5", "username": "ed5",
                             "password_hash": hash_password("pw"), "role": "editor",
                             "products": ["p-alpha"]})
    col("users").insert_one({"user_id": "u-op5", "username": "op5",
                             "password_hash": hash_password("pw"), "role": "operator",
                             "products": ["p-alpha"]})
    h = _login(client, "ed5", "pw")
    hp = _login(client, "op5", "pw")

    ids = [d["draft_id"] for d in client.get("/api/content/drafts?product_id=p-alpha", headers=h).json()]
    assert ids == ["d-a"]  # 只见 p-alpha
    assert client.get("/api/content/drafts?product_id=p-beta", headers=h).status_code == 403
    # 跨产品删除限定：删 p-beta 的草稿（带 p-alpha scope）→ 不生效
    assert client.delete("/api/content/d-b?product_id=p-alpha", headers=h).json()["ok"] is False
    assert col("content_drafts").find_one({"draft_id": "d-b"}) is not None

    pids = [p["pending_id"] for p in client.get("/api/content/pending?product_id=p-alpha", headers=hp).json()]
    assert pids == ["pf-a"]
    assert client.delete("/api/content/pending/pf-b?product_id=p-alpha", headers=hp).json()["ok"] is False

    pubs = [r["record_id"] for r in client.get("/api/publish?product_id=p-alpha", headers=h).json()]
    assert pubs == ["pub-a"]
    assert client.delete("/api/publish/pub-b?product_id=p-alpha", headers=h).json()["ok"] is False


def test_publish_inherits_product_from_draft(client: TestClient) -> None:
    col("content_drafts").insert_one({"draft_id": "d-src", "product_id": "p-gamma", "status": "approved",
                                      "publish_info": {"rev": 1, "is_ad": False, "ai_used": False, "ai_label": None, "cover_url": ""},
                                      "reviews": {"editor": {"by": "a", "ok": True}, "fact": {"by": "b", "ok": True}}})
    col("users").update_one({"username": "admin"}, {"$set": {"password_hash": hash_password("pw-adm")}})
    h = _login(client, "admin", "pw-adm")
    r = client.post("/api/publish", headers=h, json={
        "draft_id": "d-src", "channel": "官网", "published_url": "http://x", "owner": "me"})
    assert r.status_code == 200
    assert r.json()["product_id"] == "p-gamma"


def test_generator_pending_has_product(client: TestClient) -> None:
    # generate_for_gap 的 pending 与 draft 应带 product_id（不触发 LLM：无 facts 走 pending_fact 分支）
    col("gap_reports").insert_one({"report_id": "g1", "question_id": "q1",
                                   "evidence": "e", "gap_type": "coverage"})
    col("questions").insert_one({"question_id": "q1", "text": "手机哪款拍照好"})
    col("users").update_one({"username": "admin"}, {"$set": {"password_hash": hash_password("pw-adm")}})
    h = _login(client, "admin", "pw-adm")
    r = client.post("/api/content/generate?gap_id=g1&product_id=p-huawei-phone", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending_fact"
    d = col("content_drafts").find_one({"draft_id": body["draft_id"]})
    assert d["product_id"] == "p-huawei-phone"
    p = col("pending_facts").find_one({"gap_id": "g1"})
    assert p and p.get("product_id") == "p-huawei-phone"
