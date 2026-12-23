"""B2 RBAC 测试：401 未登录 / 角色 403 / 跨产品 403（TestClient + mongomock）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col


@pytest.fixture()
def client():
    # function 级：与 conftest 的 per-test fake_db 对齐（startup 会按 .env 引导 admin 进 mongomock）
    col("products").insert_one({"product_id": "p-huawei-phone", "name": "早期品牌"})
    with TestClient(app) as c:
        yield c


def _mkuser(username: str, password: str, role: str, products: list[str] | None = None) -> None:
    col("users").insert_one({"user_id": f"u-{username}", "username": username,
                             "password_hash": hash_password(password), "role": role,
                             "products": products or []})


def _token(client: TestClient, username: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_anonymous_401(client: TestClient) -> None:
    assert client.get("/api/questions?product_id=p-huawei-phone").status_code == 401
    assert client.get("/api/reports?product_id=p-huawei-phone").status_code == 401
    assert client.post("/api/runs?product_id=p-huawei-phone").status_code == 401
    assert client.get("/api/health").status_code == 200  # 健康检查仍公开


def test_client_role_only_reports(client: TestClient) -> None:
    col("products").insert_one({"product_id": "p-huawei-phone", "name": "基线产品"})
    _mkuser("cli1", "pw", "client", ["p-huawei-phone"])
    t = _token(client, "cli1", "pw")
    assert client.get("/api/reports?product_id=p-huawei-phone", headers=_h(t)).status_code == 200
    assert client.get("/api/comparisons?product_id=p-huawei-phone", headers=_h(t)).status_code == 200
    assert client.get("/api/questions?product_id=p-huawei-phone", headers=_h(t)).status_code == 403
    assert client.post("/api/runs?product_id=p-huawei-phone", headers=_h(t)).status_code == 403
    assert client.get("/api/settings/llm", headers=_h(t)).status_code == 403


def test_cross_product_403(client: TestClient) -> None:
    col("products").insert_one({"product_id": "p-alpha", "name": "A"})
    col("products").insert_one({"product_id": "p-beta", "name": "B"})
    _mkuser("op1", "pw", "operator", ["p-alpha"])
    t = _token(client, "op1", "pw")
    assert client.get("/api/questions?product_id=p-alpha", headers=_h(t)).status_code == 200
    assert client.get("/api/questions?product_id=p-beta", headers=_h(t)).status_code == 403
    assert client.post("/api/runs?product_id=p-beta", headers=_h(t)).status_code == 403
    assert client.get("/api/inspection?product_id=p-beta", headers=_h(t)).status_code == 403
    # 产品列表只见授权产品
    ps = client.get("/api/products", headers=_h(t)).json()
    assert [p["product_id"] for p in ps] == ["p-alpha"]


def test_role_matrix_smoke(client: TestClient) -> None:
    col("products").insert_one({"product_id": "p-huawei-phone", "name": "基线产品"})
    _mkuser("op2", "pw", "operator", ["p-huawei-phone"])
    _mkuser("rev1", "pw", "fact_reviewer", ["p-huawei-phone"])
    _mkuser("anno1", "pw", "annotator", ["p-huawei-phone"])
    _mkuser("ed1", "pw", "editor", ["p-huawei-phone"])
    top = _token(client, "op2", "pw")
    trev = _token(client, "rev1", "pw")
    tanno = _token(client, "anno1", "pw")
    ted = _token(client, "ed1", "pw")
    # 问句读：operator/fact_reviewer/annotator ✓，editor 也 ✓（STAFF）
    for t in (top, trev, tanno, ted):
        assert client.get("/api/questions?product_id=p-huawei-phone", headers=_h(t)).status_code == 200
    # 问句写：仅 admin/operator
    assert client.post("/api/questions/batch", headers=_h(top),
                       json={"items": ["x?"], "product_id": "p-huawei-phone"}).status_code == 200
    assert client.post("/api/questions/batch", headers=_h(trev),
                       json={"items": ["y?"], "product_id": "p-huawei-phone"}).status_code == 403
    # 事实 confirm：fact_reviewer ✓（权限够，只是没有这条），operator ✗
    assert client.post("/api/facts/f-x/confirm", headers=_h(trev)).status_code == 404
    assert client.post("/api/facts/f-x/confirm", headers=_h(top)).status_code == 403
    # 抽检回填：annotator/fact_reviewer ✓，operator ✗
    assert client.post("/api/inspection/snap-x", headers=_h(tanno),
                       json={"agree": True}).status_code == 200
    assert client.get("/api/inspection?product_id=p-huawei-phone", headers=_h(top)).status_code == 403
    # 内容草稿：editor ✓
    assert client.get("/api/content/drafts?product_id=p-huawei-phone", headers=_h(ted)).status_code == 200
    assert client.get("/api/content/drafts?product_id=p-huawei-phone", headers=_h(top)).status_code == 403
    # 待补队列：annotator ✓
    assert client.get("/api/content/pending?product_id=p-huawei-phone", headers=_h(tanno)).status_code == 200
    # 删除类：仅 admin
    assert client.delete("/api/reports/r-x", headers=_h(top)).status_code == 403
    assert client.delete("/api/questions/q-x", headers=_h(top)).status_code == 403


def test_question_batch_delete_scoped(client: TestClient) -> None:
    admin_tok = _token(client, "admin", _admin_pw())
    for i in ("a", "b"):
        col("questions").insert_one({"question_id": f"q-bd-{i}", "text": f"批删{i}?",
                                     "question_set_version": "candidate", "status": "draft",
                                     "product_id": "p-huawei-phone"})
    col("questions").insert_one({"question_id": "q-bd-x", "text": "别家?",
                                 "question_set_version": "candidate", "status": "draft",
                                 "product_id": "p-alpha"})
    _mkuser("op10", "pw", "operator", ["p-huawei-phone"])
    op_tok = _token(client, "op10", "pw")
    assert client.post("/api/questions/batch_delete", headers=_h(op_tok),
                       json={"ids": ["q-bd-a"], "product_id": "p-huawei-phone"}).status_code == 403
    r = client.post("/api/questions/batch_delete", headers=_h(admin_tok),
                    json={"ids": ["q-bd-a", "q-bd-b", "q-bd-x"], "product_id": "p-huawei-phone"})
    assert r.status_code == 200 and r.json()["marked"] == 2  # 跨产品 id 不被误删
    assert col("questions").find_one({"question_id": "q-bd-x"}).get("deleted_at") is None


def test_admin_user_management(client: TestClient) -> None:
    admin_tok = _token(client, "admin", _admin_pw())
    r = client.post("/api/settings/users", headers=_h(admin_tok),
                    json={"username": "op9", "password": "pw9", "role": "operator",
                          "products": ["p-huawei-phone"]})
    assert r.status_code == 200 and r.json()["role"] == "operator"
    assert "password_hash" not in r.json()
    assert client.post("/api/settings/users", headers=_h(admin_tok),
                       json={"username": "op9", "password": "x", "role": "operator"}
                       ).status_code == 409
    for body in ({"username": "x1", "password": "y", "role": "wizard"}, {"username": "x1", "password": "", "role": "admin"}):
        assert client.post("/api/settings/users", headers=_h(admin_tok), json=body).status_code == 422
    # 建账号只有上面这一个接口：另一个不查空口令，也不记操作
    assert client.post("/api/auth/users", headers=_h(admin_tok), json={"username": "x2", "password": ""}).status_code == 404
    # 非 admin 不能管理用户
    t = _token(client, "op9", "pw9")
    assert client.get("/api/settings/users", headers=_h(t)).status_code == 403


def _admin_pw() -> str:
    # admin 由 app startup 按 .env 引导；测试里直接重置口令以保证可登录
    col("users").update_one({"username": "admin"},
                            {"$set": {"password_hash": hash_password("test-admin-pw")}})
    return "test-admin-pw"
