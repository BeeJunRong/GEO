"""Regression tests for the documented workflow and isolation fixes."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.collector.doubao import collect_batch
from geo.db import col
from geo.pipeline.run import run_pipeline
from geo.rag.index import retrieve


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _product(pid: str, name: str) -> None:
    col("products").insert_one({"product_id": pid, "name": name, "status": "active"})


def _user(username: str, role: str, products: list[str] | None = None) -> None:
    col("users").insert_one({
        "user_id": f"u-{username}", "username": username, "role": role,
        "products": products or [], "password_hash": hash_password("pw"),
    })


def _headers(client: TestClient, username: str, password: str = "pw") -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _admin_headers(client: TestClient) -> dict[str, str]:
    col("users").update_one({"username": "admin"}, {"$set": {"password_hash": hash_password("test-admin-pw")}})
    return _headers(client, "admin", "test-admin-pw")


def test_manual_fact_is_pending_until_explicit_confirmation(client: TestClient) -> None:
    _product("p-a", "测试品牌")
    _user("op", "operator", ["p-a"])
    _user("reviewer", "fact_reviewer", ["p-a"])
    operator = _headers(client, "op")
    response = client.post("/api/facts?product_id=p-a", headers=operator, json={
        "entity": "", "fact": "测试品牌售价 59 元", "fact_type": "price",
        "source_url": "https://example.com/fact",
    })
    assert response.status_code == 200, response.text
    fact = response.json()
    assert fact["confirmed"] is False
    assert retrieve("测试品牌售价", product_id="p-a") == []

    reviewer = _headers(client, "reviewer")
    assert client.post(f"/api/facts/{fact['fact_id']}/confirm", headers=reviewer).status_code == 200
    assert len(retrieve("测试品牌售价", product_id="p-a")) == 1


def test_candidate_cannot_be_collected_and_empty_frozen_pool_fails_fast(client: TestClient) -> None:
    _product("p-a", "测试品牌")
    col("questions").insert_one({
        "question_id": "q-candidate", "question_set_version": "candidate",
        "text": "候选问题", "frozen": False, "product_id": "p-a",
    })
    with pytest.raises(ValueError, match="candidate"):
        collect_batch("candidate", product_id="p-a", no_tty=True)
    with pytest.raises(ValueError, match="没有可采集的冻结问句"):
        collect_batch("formal", product_id="p-a", no_tty=True)

    response = client.post("/api/runs?version=candidate&product_id=p-a", headers=_admin_headers(client))
    assert response.status_code == 422


def test_scoring_rejection_marks_run_partial_failed(client: TestClient) -> None:
    _product("p-a", "测试品牌")
    col("eval_snapshots").insert_one({
        "question_id": "q-invalid", "question_set_version": "formal", "platform": "doubao",
        "collect_round": 1, "collect_path": "c_web", "scoring_eligible": True, "is_sample": False,
        "product_id": "p-a", "raw_answer_full": "测试回答", "model_or_product_version": "未验证",
        "collect_method": "playwright_c_web",
    })
    result = run_pipeline(
        version="formal", platform="doubao", product_id="p-a", collect_round=1,
        do_collect=False, do_score=True, do_diagnose=False, do_report=False,
    )
    assert result["status"] == "partial_failed"
    assert result["score"]["trace_invalid"] == 1
    run = col("eval_runs").find_one({"eval_run_id": result["eval_run_id"]})
    assert run["status"] == "partial_failed"
    assert run["score_summary"]["trace_invalid"] == 1


def test_deleted_product_is_rejected_but_unauthorized_product_is_403(client: TestClient) -> None:
    _product("p-a", "产品A")
    _user("operator", "operator", ["p-a"])
    headers = _headers(client, "operator")
    col("products").update_one({"product_id": "p-a"}, {"$set": {"deleted_at": datetime.now(timezone.utc)}})
    assert client.get("/api/questions?product_id=p-a", headers=headers).status_code == 404
    assert client.get("/api/questions?product_id=p-b", headers=headers).status_code == 403


def test_entity_cannot_be_remapped_to_another_product(client: TestClient) -> None:
    _product("p-a", "产品A")
    _product("p-b", "产品B")
    _user("operator", "operator", ["p-a", "p-b"])
    response = client.post("/api/questions/generate", headers=_headers(client, "operator"), json={
        "brand": "产品B", "product_id": "p-a", "count": 1,
    })
    assert response.status_code == 422
    assert "当前产品" in response.json()["detail"]


def test_client_only_sees_explicitly_published_reports(client: TestClient) -> None:
    _product("p-a", "产品A")
    _user("client", "client", ["p-a"])
    _user("operator", "operator", ["p-a"])
    now = datetime.now(timezone.utc)
    col("report_runs").insert_many([
        {"run_id": "r-unpublished", "product_id": "p-a", "created_at": now,
         "question_set_version": "formal", "platform": "doubao", "published": False},
        {"run_id": "r-published", "product_id": "p-a", "created_at": now,
         "question_set_version": "formal", "platform": "doubao", "published": True},
    ])
    client_headers = _headers(client, "client")
    operator_headers = _headers(client, "operator")
    listed = client.get("/api/reports?product_id=p-a", headers=client_headers)
    assert listed.status_code == 200
    assert [r["run_id"] for r in listed.json()] == ["r-published"]
    assert client.get("/api/reports/r-unpublished/summary", headers=client_headers).status_code == 404

    published = client.post("/api/reports/r-unpublished/publish", headers=operator_headers, json={"published": True})
    assert published.status_code == 200, published.text
    listed = client.get("/api/reports?product_id=p-a", headers=client_headers)
    assert {r["run_id"] for r in listed.json()} == {"r-unpublished", "r-published"}
    client.post("/api/reports/r-unpublished/publish", headers=operator_headers, json={"published": False})
    listed = client.get("/api/reports?product_id=p-a", headers=client_headers)
    assert [r["run_id"] for r in listed.json()] == ["r-published"]


def test_pdf_download_route_serves_report_pdf(client: TestClient, tmp_path, monkeypatch) -> None:
    _product("p-a", "产品A")
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF-1.4\n regression")
    col("report_runs").insert_one({"run_id": "r", "product_id": "p-a", "pdf_path": str(pdf)})
    monkeypatch.setattr("geo.report.generator.REPORT_DIR", tmp_path)
    response = client.get("/api/reports/r/download/pdf", headers=_admin_headers(client))
    assert response.status_code == 200, response.text
    assert response.content == pdf.read_bytes()
    assert response.headers["content-type"].startswith("application/pdf")


def test_user_delete_is_soft_and_prevents_login(client: TestClient) -> None:
    _user("target", "operator")
    response = client.delete("/api/settings/users/u-target", headers=_admin_headers(client))
    assert response.status_code == 200, response.text
    assert col("users").find_one({"user_id": "u-target"})["deleted_at"] is not None
    assert client.post("/api/auth/login", json={"username": "target", "password": "pw"}).status_code == 401


def test_query_token_is_not_accepted_for_report_view(client: TestClient) -> None:
    response = client.get("/api/reports/r/view?token=fake")
    assert response.status_code == 401
