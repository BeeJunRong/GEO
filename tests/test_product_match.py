"""B3 产品即品牌：match 配置进入打分（别名命中/剔除词）与 products PUT。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.scoring import extract as extract_mod
from geo.scoring import r4
from geo.scoring.persist import load_scoring_inputs


def test_brand_variants_and_alias_mention() -> None:
    variants = r4._brand_variants("花西子", {"names": ["花西子"], "aliases": ["Florasis"]})
    assert variants == ["花西子", "Florasis"]
    # 别名命中 → mention=1 且位次按别名出现计算
    snap = {"_id": "t1", "collect_path": "c_web", "scoring_eligible": True,
            "question_id": "q1", "product_id": "p1", "platform": "doubao",
            "collected_at": "2026-12-22T00:00:00Z", "model_or_product_version": "未验证",
            "collect_method": "playwright_c_web",
            "raw_answer_full": "先介绍 Florasis，再谈完美日记。"}  # 仅别名出现
    doc, _, writeback = r4.score_snapshot(snap, "花西子", llm_enabled=False,
                                          brand_match={"names": ["花西子"], "aliases": ["Florasis"],
                                                       "exclude": [], "competitors": []})
    assert doc["dimensions"]["mention"]["score"] == 1.0  # 别名命中也算提及
    assert writeback["mentions_brand"] is True
    no_alias, _, _ = r4.score_snapshot(snap, "花西子", llm_enabled=False)  # 无配置则不提
    assert no_alias["dimensions"]["mention"]["score"] == 0.0


def test_extract_validate_exclude() -> None:
    answer = "在京东买 小奥汀 和 某音商城 联名"
    out = extract_mod._validate({"brands": ["京东", "小奥汀", "某音商城"], "facts": []},
                                answer, exclude_words=["某音"])
    assert out["brands"] == ["小奥汀"]  # 京东=渠道词表，某音商城=产品剔除词


def test_load_scoring_inputs_match(monkeypatch) -> None:
    col("products").insert_one({"product_id": "p-x", "name": "X100",
                                "match": {"names": ["X100"], "aliases": ["X-100"], "exclude": ["X"]},
                                "competitors": ["Y", "Z"]})
    brand_word, _facts, bm = load_scoring_inputs("p-x")
    assert brand_word == "X100"
    assert bm["aliases"] == ["X-100"] and bm["exclude"] == ["X"]
    assert bm["competitors"] == ["Y", "Z"]
    col("products").insert_one({"product_id": "p-plain", "name": "Plain"})
    _, _, bm2 = load_scoring_inputs("p-plain")  # 旧文档无 match：names 兜底为产品名
    assert bm2["names"] == ["Plain"] and bm2["aliases"] == []


def test_products_put_rbac() -> None:
    with TestClient(app) as c:
        col("users").update_one({"username": "admin"},
                                {"$set": {"password_hash": hash_password("pw-adm")}})
        col("users").insert_one({"user_id": "u-op3", "username": "op3",
                                 "password_hash": hash_password("pw"), "role": "operator",
                                 "products": ["p-alpha"]})
        col("products").insert_one({"product_id": "p-alpha", "name": "A"})
        t = c.post("/api/auth/login", json={"username": "admin", "password": "pw-adm"}).json()["token"]
        h = {"Authorization": f"Bearer {t}"}
        r = c.put("/api/products/p-alpha", headers=h, json={
            "match": {"names": ["A", "A2"], "aliases": ["Ay"], "exclude": ["AX"]},
            "competitors": ["B"]})
        assert r.status_code == 200
        assert r.json()["match"]["names"] == ["A", "A2"] and r.json()["competitors"] == ["B"]
        saved = col("products").find_one({"product_id": "p-alpha"})
        assert saved["match"]["aliases"] == ["Ay"]
        to = c.post("/api/auth/login", json={"username": "op3", "password": "pw"}).json()["token"]
        assert c.put("/api/products/p-alpha", headers={"Authorization": f"Bearer {to}"},
                     json={"name": "x"}).status_code == 403
        assert c.put("/api/products/p-none", headers=h, json={"name": "x"}).status_code == 404
