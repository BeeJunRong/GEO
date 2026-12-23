"""双审核门：机器通过不等于可投放，两类人工审核都通过才可发布。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col

PID = "p-review"
DRAFT = "d-review"


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _user(username: str, role: str) -> None:
    col("users").insert_one({
        "user_id": f"u-{username}", "username": username, "role": role,
        "products": [PID], "password_hash": hash_password("pw"),
    })


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": username, "password": "pw"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _draft(status: str = "pending_review") -> None:
    col("products").insert_one({"product_id": PID, "name": "审核品牌"})
    col("content_drafts").insert_one({
        "draft_id": DRAFT, "product_id": PID, "status": status,
        "reviews": {"content": {"decision": "pending"}, "fact": {"decision": "pending"}},
    })


def _publish(client: TestClient, headers: dict[str, str]):
    return client.post("/api/publish", headers=headers, json={
        "draft_id": DRAFT, "channel": "官网", "published_url": "https://example.com", "owner": "tester",
    })


def test_publish_blocked_until_both_reviews(client: TestClient) -> None:
    _draft()
    _user("editor-review", "editor")
    _user("fact-review", "fact_reviewer")
    editor = _login(client, "editor-review")
    reviewer = _login(client, "fact-review")

    assert _publish(client, editor).status_code == 409
    assert client.post(f"/api/content/drafts/{DRAFT}/review", headers=editor, json={
        "review_type": "content", "decision": "approved",
    }).status_code == 200
    assert _publish(client, editor).status_code == 409

    response = client.post(f"/api/content/drafts/{DRAFT}/review", headers=reviewer, json={
        "review_type": "fact", "decision": "approved",
    })
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert _publish(client, editor).status_code == 200
    assert col("publish_records").count_documents({"draft_id": DRAFT}) == 1


def test_review_roles_and_rejection(client: TestClient) -> None:
    _draft()
    _user("editor-roles", "editor")
    _user("fact-roles", "fact_reviewer")
    editor = _login(client, "editor-roles")
    reviewer = _login(client, "fact-roles")

    assert client.post(f"/api/content/drafts/{DRAFT}/review", headers=reviewer, json={
        "review_type": "content", "decision": "approved",
    }).status_code == 403
    assert client.post(f"/api/content/drafts/{DRAFT}/review", headers=editor, json={
        "review_type": "fact", "decision": "approved",
    }).status_code == 403
    assert client.post(f"/api/content/drafts/{DRAFT}/review", headers=editor, json={
        "review_type": "content", "decision": "rejected",
    }).status_code == 200
    assert col("content_drafts").find_one({"draft_id": DRAFT})["status"] == "rejected"
    assert _publish(client, editor).status_code == 409
