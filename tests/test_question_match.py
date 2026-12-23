"""AI 生成基准问句：品牌写法自动匹配真实产品（名称/别名），品牌词判定按产品写法集合（规则）。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.questions import ai_gen

PID = "p-tm-qa"
OTHER = "p-tm-other"


def _cleanup() -> None:
    col("products").delete_many({"product_id": {"$in": [PID, OTHER]}})
    col("questions").delete_many({"product_id": PID})


def test_match_product_variants() -> None:
    _cleanup()
    col("products").insert_one({"product_id": PID, "name": "星澜", "status": "active",
                                "match": {"names": ["星澜"], "aliases": ["Little Xinglan"], "exclude": []}})
    assert ai_gen.match_product("星澜")["product_id"] == PID
    assert ai_gen.match_product("little xinglan")["product_id"] == PID  # 别名大小写不敏感
    assert ai_gen.match_product("星澜眼线液笔")["product_id"] == PID  # 包含式命中
    assert ai_gen.match_product("完全不相关的名字qqq") is None
    _cleanup()


def test_generate_auto_match_and_contains(monkeypatch) -> None:
    _cleanup()
    col("products").insert_one({"product_id": PID, "name": "星澜", "status": "active", "category": "彩妆、唇釉、眼线笔",
                                "match": {"names": ["星澜"], "aliases": ["Xinglan"], "exclude": []}})
    col("products").insert_one({"product_id": OTHER, "name": "其他产品", "status": "active"})

    def fake_json(system: str, user: str, timeout: float) -> dict:
        assert "星澜" in user and "Xinglan" in user  # prompt 含产品名+别名写法
        return {"questions": [
            {"text": "Xinglan 眼线笔好用吗", "intent_layer": "B", "contains_brand_word": False},
            {"text": "学生党有什么平价彩妆推荐", "intent_layer": "C", "contains_brand_word": True},
            {"text": "油皮夏天用什么彩妆不容易花", "intent_layer": "B", "contains_brand_word": False},
            {"text": "唇釉和口红哪个更显气色", "intent_layer": "D", "contains_brand_word": False},
            {"text": "眼线笔都有哪些不同种类", "intent_layer": "A", "contains_brand_word": False},
        ]}

    monkeypatch.setattr(ai_gen, "complete_json", fake_json)
    with TestClient(app) as c:
        col("users").update_one({"username": "admin"},
                                {"$set": {"password_hash": hash_password("pw-tm")}})
        t = c.post("/api/auth/login", json={"username": "admin", "password": "pw-tm"}).json()["token"]
        h = {"Authorization": f"Bearer {t}"}
        # 输入别名写法 → 匹配到真实产品；请求产品必须一致，避免静默跨产品
        r = c.post("/api/questions/generate", headers=h,
                   json={"brand": "xinglan", "count": 5, "product_id": PID})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["matched_product"] == {"product_id": PID, "name": "星澜"}
        assert body["added"] == 5
        cb = {q["text"]: q["contains_brand_word"] for q in col("questions").find({"product_id": PID})}
        assert len(cb) == 5
        assert cb["Xinglan 眼线笔好用吗"] is True  # 别名写法命中按规则计（不信 LLM 标志）
        assert cb["学生党有什么平价彩妆推荐"] is False
        cross = c.post("/api/questions/generate", headers=h,
                       json={"brand": "xinglan", "count": 1, "product_id": OTHER})
        assert cross.status_code == 422
        assert "当前产品" in cross.json()["detail"]
        # 匹配不到真实产品 → 422 中文指引
        r2 = c.post("/api/questions/generate", headers=h,
                    json={"brand": "绝不存在品牌zz", "product_id": PID})
        assert r2.status_code == 422
        assert "未匹配到真实产品" in r2.json()["detail"]
    _cleanup()
