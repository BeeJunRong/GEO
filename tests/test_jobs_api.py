"""采集任务的接口：先预估再确认、暂停继续取消、权限和品牌隔离。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.collector import api_engines, doubao
from geo.collector.answers import Answer
from geo.db import col
from geo.jobs import quota, store, worker


@pytest.fixture()
def client(monkeypatch):
    for pid, name in (("p-a", "甲品牌"), ("p-b", "乙品牌")):
        col("products").insert_one({"product_id": pid, "name": name})
        for i in range(3):
            col("questions").insert_one({"question_id": f"{pid}-q{i}", "text": f"{pid} 问{i}", "product_id": pid,
                                         "question_set_version": "formal", "frozen": True, "intent_layer": "A"})
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(api_engines, "ask", lambda p, t: Answer("甲品牌可以看看", "m", latency_s=1.0,
                                                                cited_urls_status="ok"))
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", lambda *a, **k: None)
    with TestClient(app) as c:
        yield c


def _login(c, username="admin", role="admin", products=()):
    if role != "admin":
        col("users").insert_one({"user_id": f"u-{username}", "username": username, "role": role,
                                 "password_hash": hash_password("pw"), "products": list(products)})
    pw = "test-admin-pw" if role == "admin" else "pw"
    t = c.post("/api/auth/login", json={"username": username, "password": pw}).json()["token"]
    return {"Authorization": f"Bearer {t}"}


def _estimate(c, h, pid="p-a", **kw):
    params = {"version": "formal", "platform": "deepseek_api", "repeats": 2, "product_id": pid, **kw}
    return c.post("/api/runs/estimate", params=params, headers=h)


def _confirm(c, h, job_id, pid="p-a", confirm="true"):
    return c.post("/api/runs", params={"job_id": job_id, "confirm": confirm, "product_id": pid}, headers=h)


def _current(c, h, pid="p-a"):
    return c.get("/api/runs/current", params={"product_id": pid}, headers=h).json()


def test_estimate_then_confirm_then_run(client):
    h = _login(client)
    e = _estimate(client, h).json()
    assert (e["platform_label"], e["channel_label"]) == ("DeepSeek（官方 API）", "官方 API")
    assert (e["questions"], e["repeats"], e["total"], e["cost"]) == (3, 2, 6, None)
    assert e["remaining"] == {"day": 300, "month": 2500} and e["duration_s"] > 0
    assert "问0" not in str(e)

    assert _confirm(client, h, e["job_id"], confirm="false").status_code == 409  # 没有确认标记
    assert _confirm(client, h, "").status_code == 409  # 没看过预估
    assert not worker.work_once("w")
    r = _confirm(client, h, e["job_id"])
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert _confirm(client, h, e["job_id"]).status_code == 409  # 不能确认两次

    while worker.work_once("w"):
        pass
    cur = _current(client, h)
    job = cur["jobs"][0]
    assert (job["status"], job["done"], job["total"], job["asked"], job["cost"]) == ("done", 6, 6, 6, None)
    assert cur["collect"] == {"done": 6, "total": 6}
    assert {a["action"] for a in col("audit_logs").find()} >= {"collect_start"}


def test_plain_post_without_estimate_is_refused(client):
    r = client.post("/api/runs", params={"product_id": "p-a", "version": "formal", "confirm": "true"},
                    headers=_login(client))
    assert r.status_code == 409 and "预估" in r.json()["detail"]


def test_problems_block_confirm(client, monkeypatch):
    h = _login(client)
    e = _estimate(client, h).json()
    monkeypatch.setattr(quota, "ROUND_MAX_NO_CAP", 5)  # 看完预估之后情况变了，确认时要再查一遍
    r = _confirm(client, h, e["job_id"])
    assert r.status_code == 409 and "单轮最多" in r.json()["detail"]
    assert _estimate(client, h).json()["problems"]


@pytest.mark.parametrize("kw,status", [({"platform": "没有这个平台"}, 422), ({"repeats": 11}, 422), ({"repeats": 0}, 422),
                                       ({"scope": "x"}, 422), ({"product_id": "p-none"}, 404)])
def test_bad_estimate_parameters(client, kw, status):
    assert _estimate(client, _login(client), **kw).status_code == status


def test_scope_without_brand_questions(client):
    col("questions").update_one({"question_id": "p-a-q0"}, {"$set": {"contains_brand_word": True}})
    e = _estimate(client, _login(client), scope="no_brand").json()
    assert (e["scope"], e["questions"], e["total"]) == ("no_brand", 2, 4)


def test_doubao_cannot_be_confirmed_without_a_browser(client, monkeypatch):
    monkeypatch.setattr(doubao, "has_browser", lambda: False)
    h = _login(client)
    e = _estimate(client, h, platform="doubao").json()
    assert "这台机器不能采豆包" in e["problems"][0]
    r = _confirm(client, h, e["job_id"])
    assert r.status_code == 409 and "这台机器不能采豆包" in r.json()["detail"]
    assert _current(client, h)["jobs"] == []


def test_wrong_price_config_is_told(client, monkeypatch):
    monkeypatch.setenv("COLLECT_PRICE_DEEPSEEK_API", "两块")
    r = _estimate(client, _login(client))
    assert r.status_code == 409 and "COLLECT_PRICE_DEEPSEEK_API" in r.json()["detail"]


def test_pause_resume_cancel(client):
    h = _login(client)
    jid = _estimate(client, h).json()["job_id"]
    _confirm(client, h, jid)

    def act(action):
        return client.post(f"/api/runs/jobs/{jid}/{action}", headers=h)
    assert act("resume").status_code == 409
    assert act("pause").json()["status"] == "paused"
    job = _current(client, h)["jobs"][0]
    assert (job["status"], job["pause_reason"]) == ("paused", "已手动暂停")
    assert not worker.work_once("w")
    assert act("resume").json()["status"] == "queued"
    assert act("cancel").json()["status"] == "cancelled"
    assert act("cancel").status_code == 409 and act("pause").status_code == 409
    assert client.post("/api/runs/jobs/cj-none/pause", headers=h).status_code == 404
    assert client.post(f"/api/runs/jobs/{jid}/delete", headers=h).status_code == 422
    assert {"collect_pause", "collect_resume", "collect_cancel"} <= {a["action"] for a in col("audit_logs").find()}


def test_roles_and_product_isolation(client):
    admin = _login(client)
    jid = _estimate(client, admin, pid="p-b").json()["job_id"]
    op = _login(client, "op", "operator", ["p-a"])
    assert _estimate(client, op, pid="p-b").status_code == 403
    assert _confirm(client, op, jid, pid="p-b").status_code == 403
    assert _confirm(client, op, jid, pid="p-a").status_code == 403  # 用自己的品牌编号也打不开别家的任务
    _confirm(client, admin, jid, pid="p-b")
    assert client.post(f"/api/runs/jobs/{jid}/cancel", headers=op).status_code == 403
    assert _current(client, op)["jobs"] == []
    for i, role in enumerate(("client", "annotator", "editor", "fact_reviewer")):
        h = _login(client, f"u{i}", role, ["p-a"])
        assert _estimate(client, h).status_code == 403
        assert client.post(f"/api/runs/jobs/{jid}/pause", headers=h).status_code == 403
    assert client.post("/api/runs/estimate", params={"product_id": "p-a"}).status_code == 401


def test_two_platforms_at_once_are_counted_separately(client, monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    h = _login(client)
    for platform, repeats in (("deepseek_api", 2), ("qwen_api", 1)):
        assert _confirm(client, h, _estimate(client, h, platform=platform, repeats=repeats).json()["job_id"]).is_success
    while worker.work_once("w"):
        pass
    cur = _current(client, h)
    assert (cur["current"]["platform"], cur["collect"]) == ("qwen_api", {"done": 3, "total": 3})
    assert {(j["platform"], j["done"]) for j in cur["jobs"]} == {("deepseek_api", 6), ("qwen_api", 3)}


def test_page_is_told_when_worker_is_not_running(client):
    h = _login(client)
    assert _current(client, h) == {"current": None, "jobs": [], "worker_alive": False}
    store.renew("w1")
    assert _current(client, h)["worker_alive"] is True


def test_web_cannot_collect_without_a_job(client):
    """旧入口：网页服务自己开采集进程，绕过确认和限额，已经去掉。"""
    h = _login(client)
    assert client.post("/api/collect", params={"product_id": "p-a"}, headers=h).status_code in (404, 405)
    r = client.post("/api/retest", params={"product_id": "p-a", "do_collect": "true"}, headers=h)
    assert r.status_code == 409 and not col("eval_snapshots").count_documents({})


def test_web_request_never_waits_for_the_keyboard(client, monkeypatch):
    """网页服务是在终端里启动的时候，也不能停下来等人在那个终端上输入 y。"""
    asked = []
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _: asked.append(1) or "y")
    r = client.post("/api/retest", params={"product_id": "p-a", "do_collect": "true"}, headers=_login(client))
    assert r.status_code == 409 and not asked


def test_remote_input_endpoint_reaches_the_worker(client):
    r = client.post("/api/collect/assist", json={"text": "123", "keys": ["Enter"]}, headers=_login(client))
    assert r.json() == {"queued": 2}
    assert [d["value"] for d in col("assist_inputs").find()] == ["123", "Enter"]


def test_offline_api_previews(client, monkeypatch):
    path = "/api/runs/api-engines"
    monkeypatch.setattr(api_engines, "_post", lambda *a: pytest.fail("不能访问上游"))
    for e in api_engines.ENGINES.values():
        monkeypatch.delenv(e.key_env, raising=False)
    assert client.get(path).status_code == 401
    h = _login(client, "op", "operator", ["p-a"])
    rows = client.get(path, headers=h).json()
    assert len(rows) == 6 and not any(row["configured"] for row in rows)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "secret-must-not-appear")
    listing = client.get(path, headers=h)
    assert "secret-must-not-appear" not in listing.text
    assert [row["platform"] for row in listing.json() if row["configured"]] == ["qwen_api"]
    for row in rows:
        name = row["platform"]
        payload = {"platform": name, "question": "油皮怎么选粉底液？"}
        response = client.post(path + "/preview", headers=h, json=payload)
        assert response.status_code == 200 and "secret-must-not-appear" not in response.text
        engine = api_engines.ENGINES[name]
        assert response.json()["body"] == engine.body(engine.model, payload["question"])
        forced = client.post(path + "/preview", headers=h, json={**payload, "mode": "forced"})
        if name in ("qwen_api", "ernie_api"):
            assert forced.json()["body"] != response.json()["body"]
            assert response.json()["search_policy"] == "auto"
            assert forced.json()["search_policy"] == "required"
        else:
            assert forced.status_code == 422
    for invalid in ({"question": "  "}, {"platform": "unknown"}, {"mode": "offline"}):
        assert client.post(path + "/preview", headers=h, json={**payload, **invalid}).status_code == 422
    viewer = _login(client, "viewer", "client", ["p-a"])
    assert client.get(path, headers=viewer).status_code == 403
    assert client.post(path + "/preview", headers=viewer, json=payload).status_code == 403
    assert col("collect_jobs").count_documents({}) == 0
    assert col("collect_tasks").count_documents({}) == 0


def test_monthly_caps_isolation_and_refund(client):
    h = _login(client)
    path = "/api/runs/monthly-cap?product_id=p-a&platform=deepseek_api"
    assert client.put(path + "&limit=1", headers=h).json()["remaining"] == 1
    assert client.put(path + "&limit=3000", headers=h).status_code == 422
    assert client.put(path + "&limit=2", headers=_login(client, "op", "operator", ["p-a"])).status_code == 403
    assert quota.take("deepseek_api", "p-a") is None
    assert quota.take("deepseek_api", "p-a") == "quota_month"
    assert quota.remaining("deepseek_api") == {"day": 299, "month": 2499}
    assert quota.remaining("deepseek_api", "p-b")["month"] == 2499
    assert quota.remaining("doubao_api", "p-a")["month"] == 2499
    quota.give_back("deepseek_api", "p-a")
    assert quota.remaining("deepseek_api", "p-a")["month"] == 1
    assert quota.remaining("deepseek_api")["month"] == 2500
