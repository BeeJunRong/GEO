"""回收站：删除后列表不再显示，能恢复，留审计；级联只恢复同一批（PRD T-P0-03）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.utils.soft_delete import live, soft_delete

PID = "p-t"
P = {"product_id": PID}


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _h(client: TestClient, role: str = "admin") -> dict:
    col("users").delete_many({"username": f"u-{role}"})
    col("users").insert_one({"user_id": f"u-{role}", "username": f"u-{role}", "role": role,
                             "products": [PID], "password_hash": hash_password("pw")})
    r = client.post("/api/auth/login", json={"username": f"u-{role}", "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _seed() -> None:
    col("products").insert_one({"product_id": PID, "name": "甲"})
    col("questions").insert_many([{"question_id": f"q{i}", "text": f"问句{i}", "question_set_version": "formal", **P}
                                  for i in (1, 2)])
    col("content_drafts").insert_one({"draft_id": "d1", "title": "草稿", **P})
    col("pending_facts").insert_one({"pending_id": "pf1", "status": "pending", "missing_desc": "缺价格", **P})
    col("publish_records").insert_one({"record_id": "pub1", "published_url": "http://x", **P})
    col("report_runs").insert_one({"run_id": "r1", "created_at": datetime.now(timezone.utc), **P})
    col("retest_comparisons").insert_one({"comparison_id": "c1", "created_at": datetime.now(timezone.utc), **P})
    col("documents").insert_one({"doc_id": "doc1", "filename": "a.docx", "file_hash": "h", **P})
    col("doc_chunks").insert_one({"chunk_id": "k1", "doc_id": "doc1", "text": "t", **P})
    col("brand_facts").insert_many([
        {"fact_id": "f1", "doc_id": "doc1", "entity": "甲", "fact": "一", "fact_type": "spec", **P},
        {"fact_id": "f2", "doc_id": "doc1", "entity": "甲", "fact": "二", "fact_type": "spec", **P}])


CASES = [  # 类型, 编号, 删除地址, 列表地址, 列表里的编号字段
    ("question", "q1", "/api/questions/q1", "/api/questions", "question_id"),
    ("fact", "f1", "/api/facts/f1", "/api/facts", "fact_id"),
    ("document", "doc1", "/api/facts/documents/doc1", "/api/facts/documents", "doc_id"),
    ("report", "r1", "/api/reports/r1", "/api/reports", "run_id"),
    ("draft", "d1", "/api/content/d1", "/api/content/drafts", "draft_id"),
    ("pending", "pf1", "/api/content/pending/pf1", "/api/content/pending", "pending_id"),
    ("publish", "pub1", "/api/publish/pub1", "/api/publish", "record_id"),
    ("comparison", "c1", "/api/retest/c1", "/api/comparisons", "comparison_id"),
]


@pytest.mark.parametrize("kind,item,del_url,list_url,key", CASES, ids=[c[0] for c in CASES])
def test_delete_hides_then_restore_brings_back(client, kind, item, del_url, list_url, key):
    _seed()
    h = _h(client)
    ids = lambda: [x[key] for x in client.get(list_url, headers=h, params=P).json()]  # noqa: E731
    assert item in ids()
    assert client.delete(del_url, headers=h, params=P).json()["ok"] is True
    assert item not in ids()

    trash = client.get("/api/trash", headers=h, params=P).json()
    assert [(t["kind"], t["id"], t["deleted_by"]) for t in trash] == [(kind, item, "u-admin")]
    r = client.post("/api/trash/restore", headers=h, json={"kind": kind, "id": item, **P})
    assert r.status_code == 200, r.text
    assert item in ids()
    assert client.get("/api/trash", headers=h, params=P).json() == []
    log = col("audit_logs").find_one({"action": f"restore_{kind}"})
    assert log["target"] == item


def test_product_restore_skips_items_deleted_earlier(client):
    _seed()
    h = _h(client)
    client.delete("/api/questions/q1", headers=h, params=P)
    client.delete("/api/facts/f1", headers=h)
    client.delete(f"/api/products/{PID}", headers=h)
    assert client.get("/api/products", headers=h).json() == []
    # 产品还在回收站时，下级数据不能单独恢复
    r = client.post("/api/trash/restore", headers=h, json={"kind": "question", "id": "q2", **P})
    assert r.status_code == 409

    r = client.post("/api/trash/restore", headers=h, json={"kind": "product", "id": PID})
    assert r.json()["restored"]["products"] == 1 and r.json()["restored"]["questions"] == 1
    assert [q["question_id"] for q in col("questions").find(live(P))] == ["q2"]
    assert [f["fact_id"] for f in col("brand_facts").find(live(P))] == ["f2"]
    assert {t["id"] for t in client.get("/api/trash", headers=h, params=P).json()} == {"q1", "f1"}


def test_legacy_delete_without_batch(client):
    """改版前删掉的数据没有批次号：一分钟内的算同一批。"""
    _seed()
    at = datetime.now(timezone.utc) - timedelta(days=3)
    for name in ("products", "questions"):
        col(name).update_many(P, {"$set": {"deleted_at": at + timedelta(seconds=1 if name == "questions" else 0)}})
    col("questions").update_one({"question_id": "q1"}, {"$set": {"deleted_at": at - timedelta(days=1)}})
    r = client.post("/api/trash/restore", headers=_h(client), json={"kind": "product", "id": PID})
    assert r.json()["restored"] == {"questions": 1, "products": 1}


def test_restore_refuses_duplicates_and_unknown(client):
    _seed()
    h = _h(client)
    client.delete("/api/facts/documents/doc1", headers=h)
    col("documents").insert_one({"doc_id": "doc2", "filename": "a.docx", "file_hash": "h", **P})
    body = {"kind": "document", "id": "doc1", **P}
    assert client.post("/api/trash/restore", headers=h, json=body).status_code == 409
    assert client.post("/api/trash/restore", headers=h, json={**body, "id": "nope"}).status_code == 404
    assert client.post("/api/trash/restore", headers=h, json={**body, "kind": "users"}).status_code == 404


def test_trash_is_admin_only(client):
    _seed()
    soft_delete("questions", {"question_id": "q1"})
    for role in ("operator", "editor", "client"):
        h = _h(client, role)
        assert client.get("/api/trash", headers=h, params=P).status_code == 403
        assert client.post("/api/trash/restore", headers=h, json={"kind": "question", "id": "q1", **P}).status_code == 403


def test_deleted_draft_cannot_be_published(client):
    _seed()
    h = _h(client)
    client.delete("/api/content/d1", headers=h, params=P)
    r = client.post("/api/publish", headers=h, json={"draft_id": "d1", "channel": "官网", "published_url": "http://y", "owner": "me"})
    assert r.status_code == 404
