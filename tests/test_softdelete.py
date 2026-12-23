"""B5 软删除测试：删后列表消失、恢复 deleted_at 重现、产品级联软删、confirm=true 物理清除。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col


@pytest.fixture()
def client():
    col("products").insert_one({"product_id": "p-huawei-phone", "name": "早期品牌"})
    with TestClient(app) as c:
        yield c


def _admin_token(client: TestClient) -> str:
    col("users").update_one({"username": "admin"},
                            {"$set": {"password_hash": hash_password("test-admin-pw")}})
    r = client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_question_soft_delete_and_restore(client: TestClient) -> None:
    t = _admin_token(client)
    col("questions").insert_one({"question_id": "q-soft1", "text": "软删测试?",
                                 "question_set_version": "formal"})
    ids = [q["question_id"] for q in client.get("/api/questions?product_id=p-huawei-phone", headers=_h(t)).json()]
    assert "q-soft1" in ids
    r = client.delete("/api/questions/q-soft1", headers=_h(t))
    assert r.status_code == 200 and r.json() == {"ok": True}
    ids = [q["question_id"] for q in client.get("/api/questions?product_id=p-huawei-phone", headers=_h(t)).json()]
    assert "q-soft1" not in ids
    # 数据仍在库里（软删），恢复 deleted_at 后重新可见
    doc = col("questions").find_one({"question_id": "q-soft1"})
    assert doc and doc.get("deleted_at") is not None
    col("questions").update_one({"question_id": "q-soft1"}, {"$set": {"deleted_at": None}})
    ids = [q["question_id"] for q in client.get("/api/questions?product_id=p-huawei-phone", headers=_h(t)).json()]
    assert "q-soft1" in ids


def test_report_soft_delete(client: TestClient) -> None:
    t = _admin_token(client)
    col("report_runs").insert_one({"run_id": "r-soft1", "product_id": "p-huawei-phone",
                                   "created_at": datetime.now(timezone.utc)})
    assert "r-soft1" in [x["run_id"] for x in client.get("/api/reports?product_id=p-huawei-phone", headers=_h(t)).json()]
    assert client.delete("/api/reports/r-soft1", headers=_h(t)).json() == {"ok": True}
    assert "r-soft1" not in [x["run_id"] for x in client.get("/api/reports?product_id=p-huawei-phone", headers=_h(t)).json()]
    assert col("report_runs").find_one({"run_id": "r-soft1"}).get("deleted_at") is not None


def _seed_cascade(product_id: str) -> None:
    col("products").insert_one({"product_id": product_id, "name": "级联产品", "status": "active"})
    col("questions").insert_many([{"question_id": f"{product_id}-q1", "text": "a?",
                                   "question_set_version": "formal", "product_id": product_id},
                                  {"question_id": f"{product_id}-q2", "text": "b?",
                                   "question_set_version": "formal", "product_id": product_id}])
    col("gap_reports").insert_one({"gap_id": f"{product_id}-g1", "product_id": product_id})
    col("content_drafts").insert_one({"draft_id": f"{product_id}-d1", "product_id": product_id})
    col("retest_comparisons").insert_one({"comparison_id": f"{product_id}-c1",
                                          "product_id": product_id})


def test_product_cascade_soft_delete(client: TestClient) -> None:
    t = _admin_token(client)
    _seed_cascade("p-casc")
    r = client.delete("/api/products/p-casc", headers=_h(t))
    assert r.status_code == 200
    counts = r.json()["soft_deleted"]
    assert counts["products"] == 1 and counts["questions"] == 2
    assert counts["gap_reports"] == 1 and counts["content_drafts"] == 1
    # 产品列表与业务列表均不再可见，但文档仍在（可恢复）
    assert "p-casc" not in [p["product_id"] for p in client.get("/api/products", headers=_h(t)).json()]
    assert client.get("/api/questions?product_id=p-casc", headers=_h(t)).status_code == 404
    assert col("questions").count_documents({"product_id": "p-casc"}) == 2
    assert col("questions").find_one({"question_id": "p-casc-q1"}).get("deleted_at") is not None


def test_product_purge_confirm(client: TestClient) -> None:
    t = _admin_token(client)
    _seed_cascade("p-purge")
    r = client.delete("/api/products/p-purge?confirm=true", headers=_h(t))
    assert r.status_code == 200 and r.json()["ok"] is True
    assert col("products").count_documents({"product_id": "p-purge"}) == 0
    assert col("questions").count_documents({"product_id": "p-purge"}) == 0  # 物理清除
    assert col("audit_logs").find_one({"action": "purge_product", "target": "p-purge"})
