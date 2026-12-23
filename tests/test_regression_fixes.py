"""Regression tests for workflow and isolation fixes that remain in the merged architecture."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.pipeline.run import run_pipeline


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


def test_candidate_pipeline_is_rejected() -> None:
    with pytest.raises(ValueError, match="candidate"):
        run_pipeline(version="candidate", product_id="p-a", do_collect=False,
                     do_score=False, do_diagnose=False, do_report=False)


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


def test_user_delete_is_soft_and_prevents_login(client: TestClient) -> None:
    _user("target", "operator")
    response = client.delete("/api/settings/users/u-target", headers=_admin_headers(client))
    assert response.status_code == 200, response.text
    assert col("users").find_one({"user_id": "u-target"})["deleted_at"] is not None
    assert client.post("/api/auth/login", json={"username": "target", "password": "pw"}).status_code == 401


def test_query_token_is_not_accepted_for_report_view() -> None:
    with TestClient(app) as client:
        response = client.get("/api/reports/r/view?token=fake")
        assert response.status_code == 401
