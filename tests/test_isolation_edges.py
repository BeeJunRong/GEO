"""同 ID 不同产品不能串数据；远程输入必须带产品作用域。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.routers.diagnose import _gap_question, _gap_snapshot
from geo.auth.passwords import hash_password
from geo.db import col
from geo.utils.snapshots import valid_snapshots

PID = "p-mine"
OTHER = "p-other"


def _snapshot(question_id: str, product_id: str = PID) -> dict:
    return col("eval_snapshots").insert_one({
        "question_id": question_id, "question_set_version": "formal", "product_id": product_id,
        "raw_answer_full": "答案原文", "platform": "doubao", "collect_path": "c_web",
        "scoring_eligible": True,
    }).inserted_id


def test_other_product_question_is_not_borrowed() -> None:
    col("questions").insert_one({
        "question_id": "q-shared", "question_set_version": "formal", "product_id": OTHER,
        "text": "其他产品的私有问句", "contains_brand_word": True,
    })
    _snapshot("q-shared")
    assert valid_snapshots({"product_id": PID}) == []


def test_missing_legacy_question_is_preserved_but_deleted_is_excluded() -> None:
    _snapshot("q-missing")
    rows = valid_snapshots({"product_id": PID})
    assert len(rows) == 1 and rows[0][1] is None

    col("questions").insert_one({
        "question_id": "q-deleted", "question_set_version": "formal", "product_id": PID,
        "text": "已删除", "deleted_at": datetime.now(timezone.utc),
    })
    _snapshot("q-deleted")
    assert all(s["question_id"] != "q-deleted" for s, _ in valid_snapshots({"product_id": PID}))


def test_gap_detail_queries_are_product_scoped() -> None:
    col("questions").insert_one({
        "question_id": "q-shared", "question_set_version": "formal", "product_id": OTHER,
        "text": "其他产品问题",
    })
    snapshot_id = _snapshot("q-shared", OTHER)
    gap = {"product_id": PID, "question_id": "q-shared", "question_set_version": "formal"}
    assert _gap_snapshot(gap, snapshot_id) is None
    assert _gap_question(gap) == {}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _operator_token(client: TestClient) -> dict[str, str]:
    col("users").insert_one({
        "user_id": "u-assist-op", "username": "assist-op", "role": "operator",
        "products": [PID], "password_hash": hash_password("pw"),
    })
    response = client.post("/api/auth/login", json={"username": "assist-op", "password": "pw"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_assist_rejects_cross_product_and_accepts_own_product(client: TestClient, monkeypatch) -> None:
    col("products").insert_one({"product_id": PID, "name": "我的产品"})
    headers = _operator_token(client)
    monkeypatch.setattr("geo.collector.assist.push_text", lambda text: None)
    monkeypatch.setattr("geo.collector.assist.push_key", lambda key: None)

    forbidden = client.post(f"/api/collect/assist?product_id={OTHER}", headers=headers,
                            json={"text": "should not pass"})
    assert forbidden.status_code == 403

    allowed = client.post(f"/api/collect/assist?product_id={PID}", headers=headers,
                          json={"text": "hello"})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["product_id"] == PID
