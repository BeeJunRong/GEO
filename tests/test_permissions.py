"""合并后复查出的权限问题：公司名、报表里的脚本、初始管理员、进度推送、旧数据归属、已删的品牌。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.routers import runs
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.db import col
from geo.report import generator
from geo.utils.product_match import BASELINE_PRODUCT_ID

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture()
def api():
    col("products").insert_many([{"product_id": "p-a", "name": "甲"}, {"product_id": "p-b", "name": "乙"}])
    for name, role, products in (("boss", "admin", []), ("op", "operator", ["p-a"]), ("ed", "editor", ["p-a"]),
                                 ("both", "editor", ["p-a", "p-b"]), ("kehu", "client", ["p-a"])):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": products,
                                 "password_hash": hash_password("pw")})
    with TestClient(app) as c:
        def call(method, path, user, **kw):
            token = sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def test_new_product_is_not_put_under_another_company(api):
    col("companies").insert_one({"company_id": "c-1", "name": "别家公司"})
    col("products").update_one({"product_id": "p-a"}, {"$set": {"company_id": "c-1"}})
    assert api("POST", "/products", "boss", json={"name": "丙", "category": "美妆"}).json()["company_id"] is None
    assert api("GET", "/products", "boss").json()[0]["company_name"] == "别家公司"
    for user in ("kehu", "op"):
        [row] = api("GET", "/products", user).json()
        assert row["name"] == "甲" and not {"company_id", "company_name"} & row.keys()


def test_report_language_cannot_carry_a_script(api):
    assert api("POST", "/reports?product_id=p-a&language=zh\"><script>1</script>", "op").status_code == 422


def test_deleted_first_admin_does_not_come_back():
    sessions.ensure_admin("admin", "old-pw")
    col("users").insert_one({"user_id": "u2", "username": "boss", "role": "admin"})
    col("users").delete_one({"username": "admin"})
    assert sessions.ensure_admin("admin", "old-pw") is False
    assert not col("users").find_one({"username": "admin"})


def test_disabled_account_cannot_get_in_and_its_name_can_be_reused(api):
    """停用只做标记：登不上、列表里没有、旧会话失效；同名重新开是一个新账号。"""
    def login(pw):
        with TestClient(app) as c:
            return c.post("/api/auth/login", json={"username": "op", "password": pw}).status_code
    old = sessions.create_session({"user_id": "op"})
    assert api("DELETE", "/settings/users/op", "boss").status_code == 200
    kept = col("users").find_one({"user_id": "op"})
    assert kept["deleted_at"] and kept["deleted_by"] == "boss"
    assert col("audit_logs").find_one({"action": "delete_user", "target": "op"})["actor"]["username"] == "boss"
    assert login("pw") == 401 and sessions.get_session(old) is None
    assert "op" not in [u["username"] for u in api("GET", "/settings/users", "boss").json()]
    for method, path, kw in (("PUT", "/settings/users/op", {"json": {"password": "x"}}), ("DELETE", "/settings/users/op", {})):
        assert api(method, path, "boss", **kw).status_code == 404

    new = api("POST", "/settings/users", "boss", json={"username": "op", "password": "new-pw", "role": "operator"})
    assert new.status_code == 200 and new.json()["user_id"] != "op"
    assert (login("pw"), login("new-pw")) == (401, 200)
    assert api("POST", "/settings/users", "boss", json={"username": "op", "password": "y"}).status_code == 409


def test_session_of_a_disabled_account_is_refused(api):
    """会话没清干净也进不来。"""
    token = sessions.create_session({"user_id": "op"})
    col("users").update_one({"user_id": "op"}, {"$set": {"deleted_at": NOW}})
    assert sessions.get_session(token) is None


def test_disabled_admins_do_not_count(api):
    """两个管理员停用了一个，剩下的就是最后一个，不能再改成别的角色。"""
    col("users").insert_one({"user_id": "boss2", "username": "boss2", "role": "admin", "password_hash": "x"})
    assert api("DELETE", "/settings/users/boss2", "boss").status_code == 200
    assert api("PUT", "/settings/users/boss", "boss", json={"role": "operator"}).status_code == 409


def test_progress_stops_when_access_is_gone(api, monkeypatch):
    monkeypatch.setattr(runs.time, "sleep", lambda s: None)
    token = sessions.create_session({"user_id": "op"})
    request = SimpleNamespace(headers={"Authorization": f"Bearer {token}"}, query_params={})
    stream = runs.run_stream(request, "p-a", sessions.get_session(token)).body_iterator

    async def read():
        assert (await anext(stream)).startswith("data:")
        col("users").update_one({"user_id": "op"}, {"$set": {"products": []}})
        col("eval_runs").insert_one({"eval_run_id": "e1", "product_id": "p-a", "question_set_version": "formal",
                                     "platform": "doubao", "status": "running", "started_at": NOW})
        return [x async for x in stream]
    assert asyncio.run(asyncio.wait_for(read(), 5)) == []


def test_old_data_without_product_belongs_to_the_first_brand_only(api):
    col("products").insert_one({"product_id": BASELINE_PRODUCT_ID, "name": "早期品牌"})
    col("content_drafts").insert_one({"draft_id": "d-old", "created_at": NOW})
    col("pending_facts").insert_one({"pending_id": "f-old", "status": "pending", "product_id": None})
    col("publish_records").insert_one({"record_id": "r-old", "published_at": NOW})
    col("retest_comparisons").insert_one({"comparison_id": "c-old", "created_at": NOW})
    paths = (("/content/drafts", "ed", "/content/d-old"), ("/content/pending", "op", "/content/pending/f-old"),
             ("/publish", "ed", "/publish/r-old"), ("/comparisons", "op", None))
    for path, user, delete in paths:
        assert api("GET", f"{path}?product_id=p-a", user).json() == []
        assert len(api("GET", f"{path}?product_id={BASELINE_PRODUCT_ID}", "boss").json()) == 1
        if delete:
            assert api("DELETE", f"{delete}?product_id=p-a", user).json()["ok"] is False


def test_content_is_not_written_for_a_gap_of_another_brand(api):
    col("questions").insert_one({"question_id": "q-b", "text": "乙的问题", "product_id": "p-b"})
    col("gap_reports").insert_one({"report_id": "g-b", "question_id": "q-b", "product_id": "p-b"})
    assert api("POST", "/content/generate?product_id=p-a&gap_id=g-b", "both").status_code == 404
    assert not col("content_drafts").count_documents({})


def test_missing_gap_is_explained_in_chinese(api):
    for path in ("/content/generate", "/content/patch"):
        r = api("POST", f"{path}?product_id=p-a&gap_id=no-such", "ed")
        assert (r.status_code, r.json()["detail"]) == (404, "缺口不存在")


def test_deleted_brand_and_gap_are_closed(api, tmp_path, monkeypatch):
    from geo.collector import doubao
    monkeypatch.setattr(doubao, "SCREENSHOT_DIR", tmp_path)
    (tmp_path / "a.png").write_bytes(b"png")
    for i in (1, 2):
        sid = col("eval_snapshots").insert_one({"product_id": "p-a", "raw_answer_full": "回答",
                                                "screenshot_path": str(tmp_path / "a.png")}).inserted_id
        col("gap_reports").insert_one({"report_id": f"g{i}", "product_id": "p-a", "snapshot_id": sid, "evidence": "没提到"})
    assert api("GET", "/gaps/g1/screenshot", "op").status_code == 200
    col("gap_reports").update_one({"report_id": "g1"}, {"$set": {"deleted_at": NOW}})  # 只删缺口
    for path in ("/gaps/g1/detail", "/gaps/g1/screenshot"):
        assert api("GET", path, "op").status_code == 404
    assert api("GET", "/gaps/g2/detail", "op").status_code == 200

    assert api("DELETE", "/products/p-a", "boss").status_code == 200
    for path in ("/gaps/g2/detail", "/gaps/g2/screenshot", "/runs?product_id=p-a"):
        assert api("GET", path, "op").status_code == 404
    fact = {"fact": "容量 30ml", "fact_type": "spec", "source_url": "https://a.example"}
    for user in ("op", "boss"):
        assert api("POST", "/facts?product_id=p-a", user, json=fact).status_code == 404


def test_purge_leaves_nothing_behind(api, tmp_path, monkeypatch):
    from geo.collector import doubao
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(doubao, "SCREENSHOT_DIR", tmp_path / "shots")
    files = [tmp_path / "reports" / "r.html", tmp_path / "reports" / "r.pdf", tmp_path / "shots" / "s.png", tmp_path / "other.txt"]
    for f in files:
        f.parent.mkdir(exist_ok=True)
        f.write_text("x")
    col("report_runs").insert_one({"run_id": "r", "product_id": "p-a", "html_path": str(files[0]), "pdf_path": str(files[1])})
    col("eval_snapshots").insert_many([{"product_id": "p-a", "screenshot_path": str(files[2])},
                                       {"product_id": "p-a", "screenshot_path": str(files[3])}, {"product_id": "p-a"}])
    col("eval_runs").insert_one({"product_id": "p-a"})
    col("diagnose_runs").insert_one({"product_id": "p-a"})
    assert api("DELETE", "/products/p-a?confirm=true", "boss").status_code == 200
    assert not any(col(c).count_documents({"product_id": "p-a"}) for c in ("eval_runs", "diagnose_runs", "report_runs"))
    assert [f.exists() for f in files] == [False, False, False, True]  # 不在截图和报表目录里的不碰
