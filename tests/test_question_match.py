"""AI 生成基准问句：品牌写法自动匹配真实产品（名称/别名），品牌词判定按产品写法集合（规则）。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.questions import ai_gen

PID = "p-tm-qa"


def _cleanup() -> None:
    col("products").delete_many({"product_id": PID})
    col("questions").delete_many({"product_id": PID})


def test_match_product_variants() -> None:
    _cleanup()
    col("products").insert_one({"product_id": PID, "name": "小奥汀", "status": "active",
                                "match": {"names": ["小奥汀"], "aliases": ["Little Ondine"], "exclude": []}})
    assert ai_gen.match_product("小奥汀")["product_id"] == PID
    assert ai_gen.match_product("little ondine")["product_id"] == PID  # 别名大小写不敏感
    assert ai_gen.match_product("小奥汀眼线液笔")["product_id"] == PID  # 包含式命中
    assert ai_gen.match_product("完全不相关的名字qqq") is None
    _cleanup()


def test_generate_auto_match_and_contains(monkeypatch) -> None:
    _cleanup()
    col("products").insert_one({"product_id": PID, "name": "小奥汀", "status": "active",
                                "match": {"names": ["小奥汀"], "aliases": ["Ondine"], "exclude": []}})

    def fake_json(system: str, user: str) -> dict:
        assert "小奥汀" in user and "Ondine" in user  # prompt 含产品名+别名写法
        return {"questions": [
            {"text": "小奥汀的唇釉怎么样？", "intent_layer": "A", "contains_brand_word": True},
            {"text": "Ondine 眼线笔好用吗", "intent_layer": "B", "contains_brand_word": False},
            {"text": "有什么平价彩妆推荐", "intent_layer": "C", "contains_brand_word": False},
        ]}

    monkeypatch.setattr(ai_gen, "complete_json", fake_json)
    with TestClient(app) as c:
        col("users").update_one({"username": "admin"},
                                {"$set": {"password_hash": hash_password("pw-tm")}})
        t = c.post("/api/auth/login", json={"username": "admin", "password": "pw-tm"}).json()["token"]
        h = {"Authorization": f"Bearer {t}"}
        # 当前产品内使用别名，不能静默改写到其他 product_id
        r = c.post("/api/questions/generate", headers=h,
                   json={"brand": "ondine", "count": 3, "product_id": PID})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["matched_product"] == {"product_id": PID, "name": "小奥汀"}
        assert body["added"] == 3
        cb = {q["text"]: q["contains_brand_word"] for q in col("questions").find({"product_id": PID})}
        assert len(cb) == 3
        assert cb["Ondine 眼线笔好用吗"] is True  # 别名写法命中按规则计（不信 LLM 标志）
        assert cb["有什么平价彩妆推荐"] is False
        # 输入其他产品的别名必须拒绝，不能跨当前作用域写入
        cross = c.post("/api/questions/generate", headers=h,
                       json={"brand": "ondine", "count": 1, "product_id": "p-huawei-phone"})
        assert cross.status_code == 422
        # 匹配不到真实产品 → 422 中文指引
        r2 = c.post("/api/questions/generate", headers=h,
                    json={"brand": "绝不存在品牌zz", "product_id": PID})
        assert r2.status_code == 422
        assert "未匹配到真实产品" in r2.json()["detail"]
    _cleanup()
