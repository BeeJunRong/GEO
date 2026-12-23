"""Structured report summaries power the web first screen without leaking raw answers."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.report.summary import build_summary
from geo.scoring.engine import RULE_VERSION

PID = "p-summary"


def _row(qid: str, layer: str, branded: bool, mentioned: bool) -> dict:
    return {
        "question": {"question_id": qid, "text": qid, "intent_layer": layer,
                     "contains_brand_word": branded},
        "snapshot": {"question_id": qid, "platform": "doubao", "collect_path": "c_web",
                     "collected_at": "2026-12-22", "cited_urls": []},
        "score": {"dimensions": {"mention": {"score": float(mentioned)}},
                  "acc_items": [], "total_score": 0.5},
    }


def test_summary_has_stratified_rates_and_no_raw_answers() -> None:
    rows = [_row("q1", "A", False, True), _row("q2", "A", False, False),
            _row("q3", "G", True, True)]
    result = build_summary(
        rows, {"natural": 2, "branded": 1}, run_id="r-test", product_id=PID,
        version="formal", platform="doubao", collect_path="c_web", collect_round=1,
    )
    assert result["natural"]["questions"] == 2
    assert result["natural"]["mention"]["k"] == 1
    assert result["natural"]["mention"]["n"] == 2
    assert result["natural"]["mention"]["ci"] is not None
    assert result["natural"]["mention_by_question"]["n"] == 2
    assert result["branded"]["mention"]["k"] == 1
    assert {item["layer"] for item in result["intent_layers"]} == {"A", "G"}
    assert "raw_answer_full" not in json.dumps(result, ensure_ascii=False)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _admin_headers(client: TestClient) -> dict[str, str]:
    col("users").update_one({"username": "admin"}, {"$set": {"password_hash": hash_password("test-admin-pw")}})
    response = client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_summary_endpoint_uses_report_product_scope(client: TestClient) -> None:
    col("products").insert_one({"product_id": PID, "name": "摘要品牌"})
    col("questions").insert_one({
        "question_id": "q-summary", "question_set_version": "formal", "product_id": PID,
        "text": "摘要问题", "intent_layer": "A", "contains_brand_word": False, "frozen": True,
    })
    snapshot_id = col("eval_snapshots").insert_one({
        "question_id": "q-summary", "question_set_version": "formal", "product_id": PID,
        "platform": "doubao", "collect_path": "c_web", "scoring_eligible": True, "is_sample": False,
        "collect_round": 1, "repeat_idx": 1, "raw_answer_full": "摘要品牌不错",
        "collected_at": datetime.now(timezone.utc), "collect_method": "test",
        "model_or_product_version": "未验证", "mentions_brand": True,
    }).inserted_id
    col("scores").insert_one({
        "snapshot_id": snapshot_id, "rule_version": RULE_VERSION, "product_id": PID,
        "total_score": 0.5, "dimensions": {"mention": {"score": 1.0}}, "acc_items": [],
        "computed_at": datetime.now(timezone.utc),
    })
    col("report_runs").insert_one({
        "run_id": "r-summary", "product_id": PID, "question_set_version": "formal",
        "platform": "doubao", "collect_round": 1, "collect_path": "c_web", "include_sample": False,
    })
    response = client.get("/api/reports/r-summary/summary", headers=_admin_headers(client))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == "r-summary"
    assert body["product_id"] == PID
    assert body["natural"]["answers"] == 1
    assert body["natural"]["mention"]["k"] == 1
    assert "raw_answer_full" not in response.text
