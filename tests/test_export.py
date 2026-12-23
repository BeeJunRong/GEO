"""JSONL 导出必须保留产品隔离，并能直接被独立复算脚本消费。"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.scoring.engine import RULE_VERSION

PID = "p-export"
OTHER = "p-other-export"
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("recompute_export", ROOT / "tools" / "recompute_visibility.py")
recompute = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recompute)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _admin_headers(client: TestClient) -> dict[str, str]:
    col("users").update_one({"username": "admin"}, {"$set": {"password_hash": hash_password("test-admin-pw")}})
    response = client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _snapshot(question_id: str, product_id: str, answer: str) -> object:
    return col("eval_snapshots").insert_one({
        "question_id": question_id, "question_set_version": "formal", "product_id": product_id,
        "platform": "doubao", "collect_path": "c_web", "scoring_eligible": True, "is_sample": False,
        "collect_round": 1, "repeat_idx": 1, "raw_answer_full": answer,
        "collected_at": datetime.now(timezone.utc), "collect_method": "test",
        "model_or_product_version": "未验证", "cited_urls": [],
    }).inserted_id


def _seed() -> None:
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    col("products").insert_one({"product_id": OTHER, "name": "其他产品"})
    col("questions").insert_many([
        {"question_id": "q-natural", "question_set_version": "formal", "product_id": PID,
         "text": "平价眼线笔有哪些推荐", "intent_layer": "A", "contains_brand_word": False, "frozen": True},
        {"question_id": "q-branded", "question_set_version": "formal", "product_id": PID,
         "text": "星澜怎么样", "intent_layer": "G", "contains_brand_word": True, "frozen": True},
        # 同 ID 但属于其他产品，当前产品快照也不能借用它。
        {"question_id": "q-shared", "question_set_version": "formal", "product_id": OTHER,
         "text": "其他产品私有问题", "contains_brand_word": False, "frozen": True},
    ])
    first = _snapshot("q-natural", PID, "星澜不错")
    second = _snapshot("q-branded", PID, "星澜是彩妆品牌")
    _snapshot("q-shared", PID, "不应导出的其他产品问题答案")
    for snapshot_id, total in ((first, 0.5), (second, 0.7)):
        col("scores").insert_one({
            "snapshot_id": snapshot_id, "rule_version": RULE_VERSION, "product_id": PID,
            "total_score": total, "dimensions": {}, "computed_at": datetime.now(timezone.utc),
        })


def test_export_is_scoped_and_recompute_compatible(client: TestClient) -> None:
    _seed()
    headers = _admin_headers(client)
    response = client.get(f"/api/reports/export?product_id={PID}&version=formal&platform=doubao&collect_round=1",
                          headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["X-Export-Count"] == "2"
    rows = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert len(rows) == 2
    assert all(row["product_id"] == PID for row in rows)
    assert all({"questionId", "questionText", "engine", "answerText"} <= row.keys() for row in rows)
    assert "不应导出" not in response.text
    assert {row["score"]["total_score"] for row in rows} == {0.5, 0.7}

    free, branded = recompute.split(rows, ["星澜"], [])
    assert len(free) == 1 and len(branded) == 1
    summary = recompute.summarize(free, ["星澜"], [], times=10)
    assert (summary["k"], summary["n"]) == (1, 1)
    assert col("audit_logs").find_one({"action": "data_exported", "target": PID}) is not None


def test_export_rejects_cross_product(client: TestClient) -> None:
    col("users").insert_one({
        "user_id": "u-export-op", "username": "export-op", "role": "operator",
        "products": [PID], "password_hash": hash_password("pw"),
    })
    login = client.post("/api/auth/login", json={"username": "export-op", "password": "pw"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    response = client.get(f"/api/reports/export?product_id={OTHER}", headers=headers)
    assert response.status_code == 403
