"""知识库实体自动匹配真实产品：录入/查询写法解析到产品，匹配不到 422。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col

PID = "p-tm-fact"


def _cleanup() -> None:
    col("brand_facts").delete_many({"product_id": PID})
    col("products").delete_many({"product_id": PID})


def test_fact_entity_auto_match() -> None:
    _cleanup()
    col("products").insert_one({"product_id": PID, "name": "小奥汀", "status": "active",
                                "match": {"names": ["小奥汀"], "aliases": ["Ondine"], "exclude": []}})
    with TestClient(app) as c:
        col("users").update_one({"username": "admin"},
                                {"$set": {"password_hash": hash_password("pw-fm")}})
        t = c.post("/api/auth/login", json={"username": "admin", "password": "pw-fm"}).json()["token"]
        h = {"Authorization": f"Bearer {t}"}
        # 别名写法实体 → 规范为产品名，落库到匹配产品
        r = c.post(f"/api/facts?product_id={PID}", headers=h, json={
            "entity": "ondine", "fact": "唇釉主打镜面妆效", "fact_type": "feature", "source_url": "https://example.com/a"})
        assert r.status_code == 200, r.text
        assert r.json()["entity"] == "小奥汀" and r.json()["product_id"] == PID
        # 实体留空 → 当前产品
        r2 = c.post(f"/api/facts?product_id={PID}", headers=h, json={
            "entity": "", "fact": "眼线笔防水防汗", "fact_type": "spec", "source_url": "https://example.com/b"})
        assert r2.status_code == 200 and r2.json()["entity"] == "小奥汀"
        # 匹配不到 → 422 指引
        r3 = c.post(f"/api/facts?product_id={PID}", headers=h, json={
            "entity": "绝不存在实体zz", "fact": "x", "fact_type": "spec", "source_url": "https://e.com"})
        assert r3.status_code == 422
        assert "未匹配到真实产品" in r3.json()["detail"]
        # 查询侧：任意写法都能过滤到
        r4 = c.get(f"/api/facts?entity=Ondine&product_id={PID}", headers=h)
        assert r4.status_code == 200 and len(r4.json()) == 2
    _cleanup()
