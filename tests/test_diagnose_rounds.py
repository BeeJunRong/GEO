"""缺口诊断按轮次保留：跨 diagnose_run 不 wipe；rounds/round 过滤；详情含问句+回复全文+截图字段。"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col

PID = "p-tm-dr"
QID = "q-tm-dr"


def _cleanup() -> None:
    col("gap_reports").delete_many({"product_id": PID})
    col("diagnose_runs").delete_many({"product_id": PID})
    col("eval_snapshots").delete_many({"product_id": PID})
    col("products").delete_many({"product_id": PID})


def _seed() -> None:
    _cleanup()
    col("products").insert_one({"product_id": PID, "name": "测试牌", "status": "active"})
    col("eval_snapshots").insert_one({
        "question_id": QID, "question_set_version": "formal", "platform": "doubao",
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": False,
        "product_id": PID, "raw_answer_full": "测试牌并不是首选。",
        "mentions_brand": True, "brand_rank": 9, "collected_at": datetime.now(timezone.utc),
    })


def test_rounds_retained_and_detail() -> None:
    _seed()
    with TestClient(app) as c:
        col("users").update_one({"username": "admin"},
                                {"$set": {"password_hash": hash_password("pw-dr")}})
        t = c.post("/api/auth/login", json={"username": "admin", "password": "pw-dr"}).json()["token"]
        h = {"Authorization": f"Bearer {t}"}
        r1 = c.post(f"/api/diagnose?product_id={PID}", headers=h)
        assert r1.status_code == 200, r1.text
        n1 = r1.json()["diagnose_number"]
        ids1 = {g["report_id"] for g in c.get(f"/api/gaps?round={n1}&product_id={PID}", headers=h).json()}
        r2 = c.post(f"/api/diagnose?product_id={PID}", headers=h)
        n2 = r2.json()["diagnose_number"]
        assert n2 == n1 + 1
        # 跨轮保留：第 1 轮缺口仍在
        ids1_again = {g["report_id"] for g in c.get(f"/api/gaps?round={n1}&product_id={PID}", headers=h).json()}
        assert ids1 == ids1_again and ids1
        # 缺省=最新轮
        latest = c.get(f"/api/gaps?product_id={PID}", headers=h).json()
        assert {g["report_id"] for g in latest} != ids1
        assert all(g["diagnose_number"] == n2 for g in latest)
        # 轮次列表
        rounds = c.get(f"/api/gaps/rounds?product_id={PID}", headers=h).json()
        assert [r["diagnose_number"] for r in rounds] == [n2, n1]
        # 详情：问句原文 + 回复全文 + 截图 URL 字段
        gid = latest[0]["report_id"]
        d = c.get(f"/api/gaps/{gid}/detail", headers=h).json()
        assert d["snapshot"]["raw_answer_full"] == "测试牌并不是首选。"
        assert d["snapshot"]["screenshot_url"] is None  # 无截图
        assert c.get(f"/api/gaps/{gid}/screenshot", headers=h).status_code == 404
    _cleanup()
