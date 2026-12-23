"""打分抽检：网页和官方 API 分开出一致率；谁看的要留记录。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.db import col
from geo.scoring.r4 import RULE_VERSION

PID = "p-inspect"
AT = datetime(2026, 12, 20, tzinfo=timezone.utc)


@pytest.fixture()
def client():
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    col("users").insert_one({"user_id": "u-1", "username": "晴川", "role": "annotator", "products": [PID],
                             "password_hash": hash_password("pw")})
    with TestClient(app, headers={"Authorization": f"Bearer {sessions.create_session({'user_id': 'u-1'})}"}) as c:
        yield c


def _score(sid, platform, agree=None):
    review = {} if agree is None else {"manual_review": {"agree": agree, "reviewed_at": AT + timedelta(days=1)}}
    col("eval_snapshots").insert_one({"_id": sid, "question_id": "q1", "platform": platform, "product_id": PID,
                                      "raw_answer_full": "推荐星澜。"})
    col("scores").insert_one({"snapshot_id": sid, "rule_version": RULE_VERSION, "product_id": PID, "platform": platform,
                              "sample_flag": True, "computed_at": AT, **review})


def test_each_platform_has_its_own_agreement_rate(client):
    _score("w1", "doubao", True)
    _score("w2", "doubao", True)
    _score("a1", "deepseek_api", False)
    _score("a2", "deepseek_api", False)
    _score("b1", "qwen_api")
    stats = client.get("/api/inspection/stats", params={"product_id": PID}).json()
    assert {s["platform_label"]: (s["sampled"], s["reviewed"], s["agreement_rate"]) for s in stats} == {
        "豆包（网页）": (2, 2, 1.0), "DeepSeek（官方 API）": (2, 2, 0.0), "通义千问（官方 API）": (1, 0, None)}
    rows = client.get("/api/inspection", params={"product_id": PID}).json()
    assert {r["snapshot_id"]: r["platform_label"] for r in rows}["b1"] == "通义千问（官方 API）"


def test_review_records_who_did_it(client):
    _score("w1", "doubao")
    assert client.post("/api/inspection/w1", json={"agree": False, "category": "backup"}).json() == {"ok": True}
    row = client.get("/api/inspection", params={"product_id": PID}).json()[0]
    assert row["manual_review"]["by"] == "晴川"
    log = col("audit_logs").find_one({"action": "score_reviewed"})
    assert (log["actor"]["username"], log["target"], log["detail"]) == ("晴川", "w1", {"agree": False, "category": "backup"})
    assert client.post("/api/inspection/没有这条", json={"agree": True}).json() == {"ok": False}
    assert col("audit_logs").count_documents({"action": "score_reviewed"}) == 1  # 没改到东西就不记
