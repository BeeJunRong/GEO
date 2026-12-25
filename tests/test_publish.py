"""发布到客户账号（docs/29）。平台一律是本机的假服务器，返回按官方文档写；品牌、账号、密钥都是虚构的。

没有在真平台上测过。
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.sessions import create_session
from geo.config import get_settings
from geo.db import col
from geo.facts.versions import fact_marks
from geo.publish import accounts, platforms, sender, tasks
from geo.publish.platforms import base, baijiahao, weixin
from geo.utils.trash import purge_product

PID = "p-yun"
P = {"product_id": PID}
NOW = datetime.now(timezone.utc)
FACT = {"fact_id": "f1", "entity": "云杉", "fact": "云杉水杯容量 500 毫升，四杯是 2 升", "source_url": "https://yunshan.example/cup", "fact_type": "spec", **P}
TEXT = {"title": "云杉水杯能装多少水", "summary": "能装 500 毫升。", "body_paragraphs": ["云杉水杯容量 500 毫升。", "一天喝四杯就够 <2 升>。"]}
CONSENT = {"agreed_by": "客户市场部经理", "agreed_on": "2026-12-01", "note": "代运营合同附件二"}
INFO = {"rev": 1, "is_ad": False, "ai_used": True, "ai_label": "text", "cover_url": "https://yunshan.example/cover.jpg"}
FAKE_BJH = {"app_id": "fake-bjh-app-id", "app_token": "FAKE-bjh-token-do-not-leak"}
FAKE_WX = {"appid": "fake-wx-appid", "secret": "FAKE-wx-secret-do-not-leak"}
FAKE_ACCESS = "FAKE-wx-access-token-do-not-leak"
HIDDEN = [*FAKE_BJH.values(), *FAKE_WX.values(), FAKE_ACCESS]
BJH, TOKEN, UPLOAD, DRAFT = ("/builderinner/open/resource/article/publish", "/cgi-bin/stable_token",
                             "/cgi-bin/material/add_material", "/cgi-bin/draft/add")
ARTICLE_URL = "https://baijiahao.baidu.com/s?id=100200300"


# ---- 假平台、品牌和账号 ----

@pytest.fixture()
def platform(monkeypatch):
    """假的百家号和公众平台。replies 可以改成别的返回：(状态码, 内容)，或一个函数。"""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            path = self.path.split("?")[0]
            self.server.received.append(SimpleNamespace(path=path, query=self.path, type=self.headers["Content-Type"], body=body))
            reply = self.server.replies[path]
            status, out = reply() if callable(reply) else reply
            out = out if isinstance(out, bytes) else json.dumps(out, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(out)))
            if status == 302:
                self.send_header("Location", "/moved")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    srv.received = []
    srv.replies = {
        BJH: (200, {"errno": 0, "errmsg": "success", "data": {"article_id": "1587654321"}}),
        TOKEN: (200, {"access_token": FAKE_ACCESS, "expires_in": 7200}),
        UPLOAD: (200, {"media_id": "MEDIA-COVER", "url": "https://mmbiz.example/cover"}),
        DRAFT: (200, {"media_id": "MEDIA-DRAFT"}),
    }
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(baijiahao, "HOST", host)
    monkeypatch.setattr(weixin, "HOST", host)
    monkeypatch.setattr(weixin, "fetch_image", lambda url: SimpleNamespace(error="", html=b"fake-jpg", kind="image/jpeg"))
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr("geo.publish.sender.send_alert", lambda *a: sent.append(a) or True)
    return sent


@pytest.fixture()
def keys(tmp_path, monkeypatch):
    """密钥文件。返回一个函数，按账号编号写进去。"""
    path = tmp_path / "channel_secrets.json"
    monkeypatch.setattr(get_settings(), "channel_secrets_file", str(path))

    def write(**entries):
        path.write_text(json.dumps(entries), encoding="utf-8")
        path.chmod(0o600)
        return path
    return write


@pytest.fixture()
def api(monkeypatch, alerts):
    monkeypatch.setattr(get_settings(), "channel_secrets_file", "")
    col("products").insert_many([{"name": "云杉", **P}, {"name": "晴川", "product_id": "p-qing"}])
    col("brand_facts").insert_one(dict(FACT))
    tokens = {}
    for name, role, mine in (("ed", "editor", PID), ("ed2", "editor", PID), ("fr", "fact_reviewer", PID), ("op", "operator", PID),
                             ("an", "annotator", PID), ("cl", "client", PID), ("boss", "admin", PID),
                             ("out", "editor", "p-qing"), ("outop", "operator", "p-qing")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": [mine]})
        tokens[name] = create_session(col("users").find_one({"user_id": name}))
    with TestClient(app) as c:
        def call(method, path, user, want=200, **kw):
            r = c.request(method, "/api" + path, headers={"Authorization": f"Bearer {tokens[user]}"}, **kw)
            assert r.status_code == want, f"{method} {path} {r.status_code} {r.text}"
            return r.json()
        yield call


def draft(draft_id="d1", reviewed=True, at=None, **more):
    """一份两人审过的稿。"""
    at = at or NOW
    marks = fact_marks(list(col("brand_facts").find({"fact_id": "f1"})))
    reviews = {"editor": {"by": "ed", "ok": True, "at": at}, "fact": {"by": "fr", "ok": True, "at": at, "fact_marks": marks}} if reviewed else {}
    col("content_drafts").insert_one({"draft_id": draft_id, "rev": 1, "status": "approved", "used_fact_ids": ["f1"], "question_id": "q1",
                                      "question_text": "水杯多大合适", "prompt_version": "content_v2", "reviews": reviews, "created_at": at,
                                      **TEXT, **P, **more})
    return draft_id


def account(api, keys, platform_key="baijiahao", enabled=True, **more):
    """一个可以用的账号：有客户同意、有密钥、已启用。"""
    body = {"product_id": PID, "platform": platform_key, "name": "云杉官方", "per_day": 5, "gap_minutes": 1,
            "origin_url": "https://yunshan.example/", **more}
    aid = api("POST", "/publish/accounts", "op", json=body)["account_id"]
    api("PUT", f"/publish/accounts/{aid}", "op", json={"consent": CONSENT})
    old = json.loads(open(get_settings().channel_secrets_file, encoding="utf-8").read()) if os.path.exists(get_settings().channel_secrets_file) else {}
    keys(**old, **{aid: FAKE_WX if platform_key == "weixin" else FAKE_BJH})
    if enabled:
        api("POST", f"/publish/accounts/{aid}/state", "op", json={"enabled": True})
    return aid


def ready(api, keys, platform_key="baijiahao", **info):
    """审过的稿、选好标识、账号启用，点了发布。返回任务编号。"""
    draft()
    aid = account(api, keys, platform_key)
    api("PUT", "/publish/drafts/d1/info", "ed", json={**INFO, **info})
    return api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]


def task(tid):
    return col("publish_tasks").find_one({"task_id": tid})


def run(n=1):
    for _ in range(n):
        sender.publish_once("w1")


def skip_gap():
    """把上次发的时间拨早，不用等间隔。"""
    col("channel_accounts").update_many({}, {"$set": {"last_at": NOW - timedelta(days=1)}})


def everything(caplog=None, capfd=None):
    """数据库、日志和屏幕上的所有文字。"""
    dump = "".join(str(list(col(name).find())) for name in ("publish_tasks", "channel_accounts", "publish_records", "audit_logs"))
    out = capfd.readouterr() if capfd else None
    return dump + (caplog.text if caplog else "") + (out.out + out.err if out else "")


# ---- 渠道账号 ----

def test_account_needs_consent_and_keys_before_it_can_be_used(api, keys):
    aid = api("POST", "/publish/accounts", "op", json={"product_id": PID, "platform": "baijiahao", "name": "云杉官方", "per_day": 2,
                                                        "gap_minutes": 60, "origin_url": "https://yunshan.example/"})["account_id"]
    on = lambda want: api("POST", f"/publish/accounts/{aid}/state", "op", want, json={"enabled": True})  # noqa: E731
    assert "客户同意" in on(409)["detail"]
    for missing in CONSENT:
        api("PUT", f"/publish/accounts/{aid}", "op", 422, json={"consent": {**CONSENT, missing: " "}})
    api("PUT", f"/publish/accounts/{aid}", "op", 422, json={"consent": {**CONSENT, "agreed_on": str(date.today() + timedelta(days=2))}})
    api("PUT", f"/publish/accounts/{aid}", "op", json={"consent": CONSENT})
    assert "密钥" in on(409)["detail"]
    keys(**{aid: {"app_id": "只填了一半"}})
    assert "密钥" in on(409)["detail"]
    keys(**{aid: FAKE_BJH})
    assert on(200)["enabled"] is True
    saved = col("channel_accounts").find_one({"account_id": aid})
    assert saved["consent"]["recorded_by"] == "op" and saved["consent"]["recorded_at"]


def test_stopping_an_account_needs_a_reason(api, keys):
    aid = account(api, keys)
    api("POST", f"/publish/accounts/{aid}/state", "op", 409, json={"enabled": False, "reason": " "})
    api("POST", f"/publish/accounts/{aid}/state", "op", json={"enabled": False, "reason": "客户换人对接"})
    a = api("GET", f"/publish/board?product_id={PID}", "op")["accounts"][0]
    assert (a["enabled"], a["stopped"]["reason"], a["stopped"]["by"]) == (False, "客户换人对接", "op")


@pytest.mark.parametrize("change", [{"per_day": 0}, {"per_day": 51}, {"gap_minutes": 0}, {"name": " "}, {"platform": "别的"},
                                    {"origin_url": "yunshan.example"}, {"origin_url": ""}])
def test_bad_account_settings_are_refused(api, change):
    body = {"product_id": PID, "platform": "baijiahao", "name": "云杉官方", "per_day": 2, "gap_minutes": 60,
            "origin_url": "https://yunshan.example/", **change}
    api("POST", "/publish/accounts", "op", 422, json=body)
    assert not col("channel_accounts").count_documents({})


def test_page_only_says_whether_the_key_is_filled(api, keys, caplog):
    aid = account(api, keys)
    other = account(api, keys, "weixin", enabled=False)
    keys(**{aid: FAKE_BJH})
    board = api("GET", f"/publish/board?product_id={PID}", "boss")
    assert {a["account_id"]: a["keys_ok"] for a in board["accounts"]} == {aid: True, other: False}
    assert not [s for s in HIDDEN if s in json.dumps(board) + everything(caplog)]


def test_keys_cannot_be_sent_through_the_page(api, keys):
    aid = account(api, keys)
    for path, method in (("/publish/accounts", "POST"), (f"/publish/accounts/{aid}", "PUT")):
        schema = app.openapi()["paths"]["/api" + path.replace(aid, "{account_id}")][method.lower()]["requestBody"]["content"]
        name = schema["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]
        fields = set(app.openapi()["components"]["schemas"][name]["properties"])
        assert not {f for f in fields if any(w in f for w in ("token", "secret", "key", "password", "app"))}


@pytest.mark.parametrize("content", ["{坏的", "[]", '{"x": "不是一组"}', ""])
def test_broken_key_file_counts_as_not_filled_and_is_not_quoted(api, keys, content, caplog):
    aid = account(api, keys, enabled=False)
    with open(get_settings().channel_secrets_file, "w", encoding="utf-8") as f:
        f.write(content + FAKE_BJH["app_token"] if content == "{坏的" else content)
    r = api("POST", f"/publish/accounts/{aid}/state", "op", 409, json={"enabled": True})
    assert "密钥" in r["detail"] and FAKE_BJH["app_token"] not in str(r) + caplog.text


def test_missing_key_file_does_not_break_the_page(api, tmp_path, monkeypatch):
    api("POST", "/publish/accounts", "op", json={"product_id": PID, "platform": "weixin", "name": "云杉", "per_day": 1, "gap_minutes": 60})
    for value in ("", str(tmp_path / "没有这个文件"), str(tmp_path), os.devnull):
        monkeypatch.setattr(get_settings(), "channel_secrets_file", value)
        assert api("GET", f"/publish/board?product_id={PID}", "op")["accounts"][0]["keys_ok"] is False


@pytest.mark.skipif(os.name != "posix", reason="Windows 没有这种权限")
def test_key_file_others_can_read_is_not_used(api, keys):
    aid = account(api, keys, enabled=False)
    os.chmod(get_settings().channel_secrets_file, 0o644)
    assert "600" in api("POST", f"/publish/accounts/{aid}/state", "op", 409, json={"enabled": True})["detail"]


def test_who_can_do_what(api, keys):
    draft()
    aid = account(api, keys)
    acc = {"product_id": PID, "platform": "zhihu", "name": "云杉", "per_day": 1, "gap_minutes": 60}
    make = {"draft_id": "d1", "rev": 1, "account_id": aid}
    for user in ("cl", "an", "fr"):
        api("GET", f"/publish/board?product_id={PID}", user, 403)
    for user in ("op", "ed", "boss"):
        api("GET", f"/publish/board?product_id={PID}", user)
    for user in ("ed", "cl", "fr", "an"):  # 账号归运营管
        api("POST", "/publish/accounts", user, 403, json=acc)
        api("PUT", f"/publish/accounts/{aid}", user, 403, json={"name": "改名"})
        api("POST", f"/publish/accounts/{aid}/state", user, 403, json={"enabled": False, "reason": "x"})
    for user in ("op", "cl", "fr", "an"):  # 运营不能发
        api("PUT", "/publish/drafts/d1/info", user, 403, json=INFO)
        api("POST", "/publish/tasks", user, 403, json=make)
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    tid = api("POST", "/publish/tasks", "ed", json=make)["task_id"]
    for user in ("op", "cl", "fr", "an"):
        api("POST", f"/publish/tasks/{tid}/result", user, 403, json={"result": "cancelled"})
        api("GET", f"/publish/tasks/{tid}/package", user, 403)


def test_chosen_day_is_kept_when_the_task_is_made(api, keys):
    aid = task(ready(api, keys))["account_id"]
    draft("d9")
    api("PUT", "/publish/drafts/d9/info", "ed", json=INFO)
    tid = api("POST", "/publish/tasks", "ed", json={"draft_id": "d9", "rev": 1, "account_id": aid, "not_before": "2099-01-03"})["task_id"]
    assert task(tid)["not_before"] == "2099-01-03" and tasks.not_today(task(tid))


def test_other_brands_cannot_see_or_touch(api, keys):
    tid = ready(api, keys)
    aid = task(tid)["account_id"]
    api("GET", f"/publish/board?product_id={PID}", "out", 403)
    api("PUT", f"/publish/accounts/{aid}", "outop", 403, json={"name": "改名"})
    api("POST", f"/publish/accounts/{aid}/state", "outop", 403, json={"enabled": False, "reason": "x"})
    api("POST", "/publish/accounts", "outop", 403, json={"product_id": PID, "platform": "zhihu", "name": "云杉", "per_day": 1, "gap_minutes": 60})
    api("PUT", "/publish/drafts/d1/info", "out", 403, json=INFO)
    api("POST", f"/publish/tasks/{tid}/result", "out", 403, json={"result": "cancelled"})
    api("GET", f"/publish/tasks/{tid}/package", "out", 403)
    assert api("GET", "/publish/board?product_id=p-qing", "out")["tasks"] == []
    # 自己品牌的稿，也不能发到别的品牌的账号上
    draft("d2", product_id="p-qing", used_fact_ids=[], reviews={"editor": {"by": "a", "ok": True, "at": NOW}, "fact": {"by": "b", "ok": True, "at": NOW}})
    api("PUT", "/publish/drafts/d2/info", "out", json=INFO)
    api("POST", "/publish/tasks", "out", 403, json={"draft_id": "d2", "rev": 1, "account_id": aid})
    r = api("POST", "/publish/tasks", "boss", 409, json={"draft_id": "d2", "rev": 1, "account_id": aid})
    assert "品牌" in r["detail"]


# ---- 审过才能发，选好才能发 ----

def test_only_a_reviewed_draft_can_be_sent(api, keys):
    draft(reviewed=False)
    aid = account(api, keys)
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    make = {"draft_id": "d1", "rev": 1, "account_id": aid}
    assert "审核" in api("POST", "/publish/tasks", "ed", 409, json=make)["detail"]
    same = {"ok": True, "by": "ed", "at": NOW}
    col("content_drafts").update_one({}, {"$set": {"reviews": {"editor": same, "fact": same}, "publishable": True}})
    assert "同一个人" in api("POST", "/publish/tasks", "ed", 409, json=make)["detail"]
    assert not col("publish_tasks").count_documents({})


def test_ad_and_ai_choices_have_no_default(api, keys):
    draft()
    aid = account(api, keys)
    make = {"draft_id": "d1", "rev": 1, "account_id": aid}
    assert "广告" in api("POST", "/publish/tasks", "ed", 409, json=make)["detail"]
    for missing in ("is_ad", "ai_used"):
        api("PUT", "/publish/drafts/d1/info", "ed", 422, json={k: v for k, v in INFO.items() if k != missing})
    api("PUT", "/publish/drafts/d1/info", "ed", 409, json={**INFO, "ai_label": None})  # 用了 AI 就要说怎么标识
    r = api("PUT", "/publish/drafts/d1/info", "ed", 409, json={**INFO, "ai_used": False, "ai_label": None})
    assert "系统写的" in r["detail"]
    assert "publish_info" not in col("content_drafts").find_one({})


def test_choices_are_for_one_version_only(api, keys):
    draft()
    aid = account(api, keys)
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    api("PUT", "/content/drafts/d1", "ed", json={**TEXT, "rev": 1, "title": "云杉水杯到底能装多少水"})
    api("PUT", "/publish/drafts/d1/info", "ed", 409, json=INFO)  # 看的还是旧版
    api("POST", "/content/drafts/d1/review", "ed", json={"kind": "editor", "ok": True, "rev": 2})
    api("POST", "/content/drafts/d1/review", "fr", json={"kind": "fact", "ok": True, "rev": 2})
    assert "广告" in api("POST", "/publish/tasks", "ed", 409, json={"draft_id": "d1", "rev": 2, "account_id": aid})["detail"]
    api("POST", "/publish/tasks", "ed", 409, json={"draft_id": "d1", "rev": 1, "account_id": aid})


@pytest.mark.parametrize("change,why", [({"title": "太短了"}, "8"), ({"title": "云" * 41}, "40"), ({"body_paragraphs": ["云" * 20001]}, "20000"),
                                        ({"kind": "patch"}, "自己的页面")])
def test_draft_that_does_not_fit_is_refused_with_a_reason(api, keys, change, why):
    draft(**change)
    aid = account(api, keys)
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    assert why in api("POST", "/publish/tasks", "ed", 409, json={"draft_id": "d1", "rev": 1, "account_id": aid})["detail"]


def test_baijiahao_cannot_rely_on_the_platform_label(api, keys):
    draft()
    aid = account(api, keys)
    api("PUT", "/publish/drafts/d1/info", "ed", json={**INFO, "ai_label": "platform"})
    assert "正文" in api("POST", "/publish/tasks", "ed", 409, json={"draft_id": "d1", "rev": 1, "account_id": aid})["detail"]


def test_one_version_one_account_one_task(api, keys):
    tid = ready(api, keys)
    make = {"draft_id": "d1", "rev": 1, "account_id": task(tid)["account_id"]}
    assert "已经有" in api("POST", "/publish/tasks", "ed", 409, json=make)["detail"]
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "cancelled"})
    assert api("POST", "/publish/tasks", "ed", json=make)["task_id"] == tid  # 取消过的重新用同一条
    assert col("publish_tasks").count_documents({}) == 1 and task(tid)["status"] == "waiting"


# ---- 百家号 ----

def test_baijiahao_accepts_and_waits_for_its_review(api, keys, platform, alerts, caplog, capfd):
    tid = ready(api, keys, is_ad=True)
    with caplog.at_level("DEBUG"):
        run(3)  # 再转几圈也只发一次
    [got] = platform.received
    body = json.loads(got.body)
    assert got.path == BJH and "?" not in got.query and got.type.startswith("application/json")
    assert (body["app_id"], body["app_token"]) == tuple(FAKE_BJH.values())
    assert body["title"] == TEXT["title"] and body["origin_url"] == "https://yunshan.example/" and body["is_original"] == 0
    assert json.loads(body["cover_images"]) == [{"src": INFO["cover_url"]}]
    assert body["content"] == ("<p>广告</p><p>云杉水杯容量 500 毫升。</p><p>一天喝四杯就够 &lt;2 升&gt;。</p>"
                               "<p>本文由 AI 辅助生成，经人工审核。</p>")
    t = task(tid)
    assert (t["status"], t["platform_ref"], t["attempt"]) == ("in_review", "1587654321", 1)
    assert not col("publish_records").count_documents({}), "平台还没审完，不能算已发布"
    assert not alerts and not [s for s in HIDDEN if s in everything(caplog, capfd)]


def test_baijiahao_without_a_cover_goes_to_its_draft_box(api, keys, platform):
    tid = ready(api, keys, cover_url="")
    run()
    assert "cover_images" not in json.loads(platform.received[0].body)
    assert task(tid)["status"] == "draft_box"
    [t] = api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]
    assert "封面" in t["next"]["what"]


@pytest.mark.parametrize("errno", [60000005, 60000009, 60001001, 60001008, 60001009])
def test_account_trouble_stops_the_account_and_tells_people(api, keys, platform, alerts, errno, caplog, capfd):
    platform.replies[BJH] = (200, {"errno": errno, "errmsg": f"bad {FAKE_BJH['app_token']}"})
    tid = ready(api, keys)
    draft("d2")
    api("PUT", "/publish/drafts/d2/info", "ed", json=INFO)
    aid = task(tid)["account_id"]
    second = api("POST", "/publish/tasks", "ed", json={"draft_id": "d2", "rev": 1, "account_id": aid})["task_id"]
    with caplog.at_level("DEBUG"):
        run()
        skip_gap()
        run(3)
    a = col("channel_accounts").find_one({"account_id": aid})
    assert len(platform.received) == 1, "停了以后别的稿也不能再发"
    assert (task(tid)["status"], task(second)["status"]) == ("failed", "waiting") and str(errno) in task(tid)["reason"]
    assert (a["enabled"], a["stopped"]["by"]) == (False, "系统") and str(errno) in a["stopped"]["reason"]
    [(kind, title, detail)] = alerts
    assert kind == "publish_failed" and aid in title + detail and "云杉" not in title + detail
    assert col("audit_logs").find_one({"action": "channel_account_stopped", "target": aid})
    assert not [s for s in HIDDEN if s in everything(caplog, capfd) + str(alerts)]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_refused_at_the_door_also_stops_the_account(api, keys, platform, status):
    platform.replies[BJH] = (status, b"")
    tid = ready(api, keys)
    run()
    assert task(tid)["status"] == "failed" and col("channel_accounts").find_one({})["enabled"] is False


@pytest.mark.parametrize("errno", [2, 60001003])
def test_refused_article_is_failed_and_the_account_goes_on(api, keys, platform, alerts, errno):
    platform.replies[BJH] = (200, {"errno": errno, "errmsg": "param error"})
    tid = ready(api, keys)
    run(3)
    a = col("channel_accounts").find_one({})
    assert (task(tid)["status"], a["enabled"], a["day_used"], len(platform.received)) == ("failed", True, 0, 1)
    assert "param error" in task(tid)["reason"] and len(alerts) == 1


@pytest.mark.parametrize("reply", [
    (200, {"errno": 4, "errmsg": "db"}), (200, {"errno": 5, "errmsg": "db"}), (200, {"errno": 60000006, "errmsg": "x"}),
    (200, {"errno": 60000020, "errmsg": "x"}), (200, {"errno": 12345, "errmsg": "没见过"}), (500, b"oops"), (502, b"<html>"),
    (302, b""), (404, b""), (200, b"<html>login</html>"), (200, b""), (200, []), (200, {}), (200, {"errno": "0"}),
    (200, {"errno": 0, "errmsg": "success"}), (200, {"errno": 0, "data": {"article_id": ""}}),
], ids=str)
def test_unclear_answers_are_never_sent_again(api, keys, platform, alerts, reply):
    platform.replies[BJH] = reply
    tid = ready(api, keys)
    run()
    skip_gap()
    platform.replies[BJH] = (200, {"errno": 0, "data": {"article_id": "9"}})
    run(3)
    assert (task(tid)["status"], len(platform.received), len(alerts)) == ("unknown", 1, 1)
    assert col("channel_accounts").find_one({})["day_used"] == 1, "可能已经发出去了，次数不能退"
    assert not col("publish_records").count_documents({})


def test_timeout_is_unclear(api, keys, platform, monkeypatch, caplog, capfd):
    monkeypatch.setattr(base, "TIMEOUT_S", 0.3)
    platform.replies[BJH] = lambda: time.sleep(1.2) or (200, {"errno": 0, "data": {"article_id": "9"}})
    tid = ready(api, keys)
    with caplog.at_level("DEBUG"):
        run()
        skip_gap()
        run(2)
    assert (task(tid)["status"], len(platform.received)) == ("unknown", 1)
    assert not [s for s in HIDDEN if s in everything(caplog, capfd)]


def test_no_network_is_unclear(api, keys, monkeypatch, caplog, capfd):
    monkeypatch.setattr(baijiahao, "HOST", "http://127.0.0.1:9")
    tid = ready(api, keys)
    with caplog.at_level("DEBUG"):
        run(2)
    assert task(tid)["status"] == "unknown" and not [s for s in HIDDEN if s in everything(caplog, capfd)]


def test_a_bug_while_sending_is_unclear_too(api, keys, monkeypatch, capfd):
    def boom(*a, **k):
        raise RuntimeError(f"带着密钥的报错 {FAKE_BJH['app_token']}")
    monkeypatch.setattr(httpx, "post", boom)
    tid = ready(api, keys)
    run(2)
    assert task(tid)["status"] == "unknown" and FAKE_BJH["app_token"] not in everything(capfd=capfd)


# ---- 进程中断、同时抢 ----

def test_process_killed_while_sending_is_unclear(api, keys, platform, alerts, monkeypatch):
    class Killed(BaseException):
        pass

    def die(*a, **k):
        raise Killed
    tid = ready(api, keys)
    monkeypatch.setattr(platforms.PLATFORMS["baijiahao"], "send", die, raising=False)
    with pytest.raises(Killed):
        run()
    assert task(tid)["status"] == "sending"
    monkeypatch.undo()
    sender.publish_once("w2")
    assert task(tid)["status"] == "sending", "租约还没过期，可能还在发"
    col("publish_tasks").update_one({}, {"$set": {"lease_until": NOW - timedelta(minutes=5)}})
    for _ in range(3):
        sender.publish_once("w2")
    assert task(tid)["status"] == "unknown" and "中断" in task(tid)["reason"]
    assert not platform.received, "不能接着发"


def test_a_late_answer_still_counts(api, keys, platform):
    """租约过期后才收到平台的回答：结果是真的，要记上。人已经处理过的不再改。"""
    def slow():
        col("publish_tasks").update_one({}, {"$set": {"status": "unknown"}, "$unset": {"lease_owner": ""}})
        return 200, {"errno": 0, "data": {"article_id": "9"}}
    platform.replies[BJH] = slow
    tid = ready(api, keys)
    run()
    assert task(tid)["status"] == "in_review"


def test_a_late_answer_does_not_undo_what_people_decided(api, keys, platform):
    def slow():
        col("publish_tasks").update_one({}, {"$set": {"status": "published"}})
        return 200, {"errno": 60001009, "errmsg": "x"}
    platform.replies[BJH] = slow
    tid = ready(api, keys)
    run()
    assert task(tid)["status"] == "published"


def test_lease_is_renewed_while_the_process_is_alive(api, keys):
    from geo.jobs import store
    tid = ready(api, keys)
    col("publish_tasks").update_one({}, {"$set": {"status": "sending", "lease_owner": "w1", "lease_until": NOW - timedelta(minutes=5)}})
    store.renew("w1")
    sender.publish_once("w2")
    assert task(tid)["status"] == "sending"


def test_two_workers_at_the_same_time_send_once(api, keys, platform, monkeypatch):
    """两个进程都看到这一条待发，只有一个能抢到。"""
    tid = ready(api, keys)
    real, seen = sender._claim, []

    def interleaved(t, worker):
        if not seen:
            seen.append(worker)
            sender.publish_once("w2")
        return real(t, worker)
    monkeypatch.setattr(sender, "_claim", interleaved)
    run()
    assert len(platform.received) == 1 and task(tid)["attempt"] == 1


def test_database_refuses_a_second_task(api, keys):
    from pymongo.errors import DuplicateKeyError
    tid = ready(api, keys)
    again = {k: v for k, v in task(tid).items() if k != "_id"} | {"task_id": "pt-other"}
    with pytest.raises(DuplicateKeyError):
        col("publish_tasks").insert_one(again)


# ---- 发之前再查一次 ----

@pytest.mark.parametrize("what", ["fact", "edit", "reject", "delete", "swap"])
def test_checked_again_right_before_sending(api, keys, platform, alerts, what):
    tid = ready(api, keys)
    if what == "fact":
        col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"fact": "云杉水杯容量 450 毫升"}})
    elif what == "edit":
        api("PUT", "/content/drafts/d1", "ed", json={**TEXT, "rev": 1, "title": "云杉水杯究竟能装多少水"})
    elif what == "reject":
        api("POST", "/content/drafts/d1/review", "fr", json={"kind": "fact", "ok": False, "rev": 1})
    elif what == "delete":
        api("DELETE", f"/content/d1?product_id={PID}", "ed")
    else:  # 绕过审核直接改库里的文字
        col("content_drafts").update_one({}, {"$set": {"body_paragraphs": ["没审过的话。"]}})
    run(2)
    assert task(tid)["status"] == "failed" and task(tid)["reason"] and not platform.received
    api("POST", f"/publish/tasks/{tid}/result", "ed", 409, json={"result": "not_sent"})  # 没处理好，不能重新发


def test_deleted_brand_is_not_sent(api, keys, platform):
    tid = ready(api, keys)
    api("DELETE", f"/products/{PID}", "boss")
    run(2)
    assert not platform.received and task(tid)["status"] == "waiting"


def test_what_is_sent_is_what_was_reviewed(api, keys, platform):
    """刚查完、还没发出去时稿子被改了：发的仍是审过的那一版。"""
    tid = ready(api, keys)
    real = sender._recheck

    def edited_right_after(*a):
        out = real(*a)
        col("content_drafts").update_one({}, {"$set": {"title": "没审过的标题没审过"}})
        return out
    sender._recheck, keep = edited_right_after, real
    try:
        run()
    finally:
        sender._recheck = keep
    assert json.loads(platform.received[0].body)["title"] == TEXT["title"] and task(tid)["content"] == TEXT


# ---- 每天几篇、间隔 ----

def test_daily_limit_and_gap(api, keys, platform):
    aid = account(api, keys, per_day=2, gap_minutes=60)
    ids = []
    for i in range(3):
        draft(f"d{i}")
        api("PUT", f"/publish/drafts/d{i}/info", "ed", json=INFO)
        ids.append(api("POST", "/publish/tasks", "ed", json={"draft_id": f"d{i}", "rev": 1, "account_id": aid})["task_id"])
    run(3)
    assert [task(t)["status"] for t in ids] == ["in_review", "waiting", "waiting"]
    waiting = [t for t in api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"] if t["status"] == "waiting"]
    assert "间隔" in waiting[0]["next"]["what"]
    skip_gap()
    run(3)
    skip_gap()
    run(3)
    assert [task(t)["status"] for t in ids] == ["in_review", "in_review", "waiting"]
    waiting = [t for t in api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"] if t["status"] == "waiting"]
    assert "今天" in waiting[0]["next"]["what"]
    col("channel_accounts").update_one({}, {"$set": {"day": "2026-01-01"}})  # 第二天
    skip_gap()
    run()
    assert task(ids[2])["status"] == "in_review" and len(platform.received) == 3


def test_place_is_taken_in_one_step(api, keys):
    """两个进程同时占最后一个名额，只有一个能占到。"""
    a = col("channel_accounts").find_one({"account_id": account(api, keys, per_day=2, gap_minutes=60)})
    assert [accounts.take(a), accounts.take(a)] == [True, False], "间隔不够"
    skip_gap()
    assert accounts.take(a) is True
    skip_gap()
    assert accounts.take(a) is False, "间隔够了，但是今天满了"
    api("POST", f"/publish/accounts/{a['account_id']}/state", "op", json={"enabled": False, "reason": "客户叫停"})
    col("channel_accounts").update_one({}, {"$set": {"day": None}})
    assert accounts.take(a) is False, "刚被停用"


# ---- 审核通过后自动发 ----

def test_auto_sends_only_what_was_approved_after_it_was_turned_on(api, keys, platform):
    draft("old", at=NOW - timedelta(days=3))
    aid = account(api, keys)
    api("PUT", f"/publish/accounts/{aid}", "op", json={"auto": True})
    draft("new", reviewed=False)
    draft("nolabel", at=NOW + timedelta(minutes=1))
    for d in ("old", "new"):
        api("PUT", f"/publish/drafts/{d}/info", "ed", json=INFO)
    run(2)
    assert not col("publish_tasks").count_documents({})
    api("POST", "/content/drafts/new/review", "ed", json={"kind": "editor", "ok": True, "rev": 1})
    api("POST", "/content/drafts/new/review", "fr", json={"kind": "fact", "ok": True, "rev": 1})
    run(3)
    [t] = col("publish_tasks").find({})
    assert (t["draft_id"], t["status"], t["created_by"], len(platform.received)) == ("new", "in_review", "自动", 1)


def test_auto_does_not_send_what_does_not_fit_and_says_why(api, keys, platform):
    """模型写的标题常常超过 40 个字。不会自动发，页面上要看得到原因。"""
    aid = account(api, keys)
    api("PUT", f"/publish/accounts/{aid}", "op", json={"auto": True})
    draft(at=datetime.now(timezone.utc) + timedelta(minutes=1), title="云" * 44)
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    run(2)
    assert not col("publish_tasks").count_documents({}) and not platform.received
    [d] = api("GET", f"/publish/board?product_id={PID}", "ed")["drafts"]
    assert "44" in d["not_for"][aid]


def test_auto_does_not_bring_back_a_cancelled_one(api, keys, platform):
    aid = account(api, keys)
    api("PUT", f"/publish/accounts/{aid}", "op", json={"auto": True})
    draft(at=datetime.now(timezone.utc) + timedelta(minutes=1))
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    tid = api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "cancelled"})
    run(3)
    assert task(tid)["status"] == "cancelled" and not platform.received


@pytest.mark.parametrize("key", ["weixin", "zhihu"])
def test_auto_is_only_for_platforms_that_publish_by_interface(api, keys, key):
    aid = account(api, keys, key)
    assert "自动" in api("PUT", f"/publish/accounts/{aid}", "op", 409, json={"auto": True})["detail"]


# ---- 公众号 ----

def test_weixin_only_writes_a_draft(api, keys, platform, caplog, capfd):
    tid = ready(api, keys, "weixin")
    with caplog.at_level("DEBUG"):
        run(3)
    assert [r.path for r in platform.received] == [TOKEN, UPLOAD, DRAFT], "只能有这三步，不能有发布或群发"
    token, upload, add = platform.received
    assert json.loads(token.body) == {"grant_type": "client_credential", "appid": FAKE_WX["appid"], "secret": FAKE_WX["secret"]}
    assert "type=image" in upload.query and b'name="media"' in upload.body and b"fake-jpg" in upload.body
    [article] = json.loads(add.body)["articles"]
    assert (article["title"], article["thumb_media_id"], article["digest"]) == (TEXT["title"], "MEDIA-COVER", TEXT["summary"])
    assert article["content"].startswith("<p>云杉水杯容量 500 毫升。</p>") and "AI 辅助生成" in article["content"]
    assert not {"need_open_comment", "only_fans_can_comment"} & set(article)
    assert "\\u" not in add.body.decode(), "转成 \\u 的中文会原样显示在草稿里"
    assert (task(tid)["status"], task(tid)["platform_ref"]) == ("draft_box", "MEDIA-DRAFT")
    assert not [s for s in HIDDEN if s in everything(caplog, capfd)]
    [t] = api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]
    assert "公众平台" in t["next"]["what"] and "AI" in t["next"]["what"]


def test_weixin_waits_for_a_cover(api, keys, platform):
    tid = ready(api, keys, "weixin", cover_url="")
    run(2)
    assert task(tid)["status"] == "waiting" and not platform.received
    [t] = api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]
    assert "封面" in t["next"]["what"]
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)  # 补上以后接着发
    run()
    assert task(tid)["status"] == "draft_box"


def test_weixin_cover_that_cannot_be_fetched(api, keys, platform, monkeypatch):
    monkeypatch.setattr(weixin, "fetch_image", lambda url: SimpleNamespace(error="没能连上这个网址", html=b"", kind=""))
    tid = ready(api, keys, "weixin")
    run()
    assert task(tid)["status"] == "failed" and "封面" in task(tid)["reason"] and DRAFT not in [r.path for r in platform.received]


@pytest.mark.parametrize("step", [TOKEN, UPLOAD, DRAFT])
@pytest.mark.parametrize("code,status,enabled", [(40125, "failed", False), (40164, "failed", False), (45009, "failed", False),
                                                 (48001, "failed", False), (45003, "failed", True), (-1, "unknown", True), (99999, "unknown", True)])
def test_weixin_errors(api, keys, platform, step, code, status, enabled, caplog, capfd):
    echo = FAKE_WX["secret"] + ("" if step == TOKEN else FAKE_ACCESS)  # 报错里带着密钥
    platform.replies[step] = (200, {"errcode": code, "errmsg": f"x {echo}"})
    tid = ready(api, keys, "weixin")
    with caplog.at_level("DEBUG"):
        run()
        skip_gap()
        run(2)
    assert (task(tid)["status"], col("channel_accounts").find_one({})["enabled"]) == (status, enabled)
    assert str(code) in task(tid)["reason"] and [r.path for r in platform.received][-1] == step
    assert not [s for s in HIDDEN if s in everything(caplog, capfd)]


def test_weixin_title_limit(api, keys):
    draft(title="云" * 33)
    aid = account(api, keys, "weixin")
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    assert "32" in api("POST", "/publish/tasks", "ed", 409, json={"draft_id": "d1", "rev": 1, "account_id": aid})["detail"]


# ---- 备稿 ----

def test_copy_platform_gives_text_and_a_todo_list(api, keys, platform):
    draft(title="云杉水杯能装多少水，一天喝几杯才够用呢")
    aid = account(api, keys, "xiaohongshu")
    api("PUT", "/publish/drafts/d1/info", "ed", json={**INFO, "is_ad": True, "ai_label": "both"})
    tid = api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]
    run(3)
    assert task(tid)["status"] == "waiting" and not platform.received, "备稿平台系统不碰"
    p = api("GET", f"/publish/tasks/{tid}/package", "ed")
    assert p["body"].split("\n\n") == ["广告", *TEXT["body_paragraphs"], "本文由 AI 辅助生成，经人工审核。"]
    assert (p["title_max"], p["body_max"], p["title_len"]) == (20, 1000, 19)
    todo = "".join(p["todo"])
    assert "AI" in todo and "广告" in todo and "填" in todo


def test_too_long_title_is_pointed_out_not_cut(api, keys):
    draft(title="云" * 25)
    aid = account(api, keys, "xiaohongshu")
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    tid = api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]
    p = api("GET", f"/publish/tasks/{tid}/package", "ed")
    assert p["title"] == "云" * 25 and "20" in "".join(p["warnings"])


def test_text_is_not_given_out_after_a_fact_changed_or_account_stopped(api, keys):
    tid = ready(api, keys, "zhihu")
    aid = task(tid)["account_id"]
    api("POST", f"/publish/accounts/{aid}/state", "op", json={"enabled": False, "reason": "客户叫停"})
    assert "停用" in api("GET", f"/publish/tasks/{tid}/package", "ed", 409)["detail"]
    api("POST", f"/publish/accounts/{aid}/state", "op", json={"enabled": True})
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"fact": "云杉水杯容量 450 毫升"}})
    assert "事实" in api("GET", f"/publish/tasks/{tid}/package", "ed", 409)["detail"]


def test_copy_platforms_also_keep_the_daily_limit(api, keys):
    aid = account(api, keys, "zhihu", per_day=1)
    ids = []
    for i in range(2):
        draft(f"d{i}")
        api("PUT", f"/publish/drafts/d{i}/info", "ed", json=INFO)
        ids.append(api("POST", "/publish/tasks", "ed", json={"draft_id": f"d{i}", "rev": 1, "account_id": aid})["task_id"])
    api("POST", f"/publish/tasks/{ids[0]}/result", "ed", json={"result": "published", "url": "https://zhuanlan.zhihu.example/p/1"})
    assert "今天" in api("GET", f"/publish/tasks/{ids[1]}/package", "ed", 409)["detail"]


# ---- 人填结果、投放登记 ----

def test_published_goes_into_the_records(api, keys, platform):
    tid = ready(api, keys)
    run()
    url = {"result": "published", "url": ARTICLE_URL}
    api("POST", f"/publish/tasks/{tid}/result", "ed", json=url)
    [r] = col("publish_records").find({})
    assert (r["question_id"], r["platform"], r["channel"], r["site"]) == ("q1", "baijiahao", "百家号", "baijiahao.baidu.com")
    assert (r["draft_id"], r["rev"], r["task_id"], r["published_url"], r["owner"]) == ("d1", 1, tid, ARTICLE_URL, "ed")
    assert r["info"]["is_ad"] is False and r["info"]["ai_used"] is True and r["info"]["ai_label"] == "text"
    assert r["content"] == TEXT and r["reviews"]["fact"]["by"] == "fr" and r["consent"]["agreed_by"] == CONSENT["agreed_by"]
    assert task(tid)["status"] == "published" and task(tid)["published_url"] == ARTICLE_URL
    [shown] = api("GET", f"/publish?product_id={PID}", "ed")
    assert shown["record_id"] == r["record_id"] and "content" not in shown
    # 网址填错了可以改，还是同一条
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={**url, "url": ARTICLE_URL + "1"})
    [again] = col("publish_records").find({})
    assert again["published_url"] == ARTICLE_URL + "1" and again["published_at"] == r["published_at"]


@pytest.mark.parametrize("url", ["", "dryrun://published/d1", "baijiahao.baidu.com/s?id=1", "javascript:alert(1)", "https://", "ftp://a.example/x",
                                 "https://u:p@a.example/x"])
def test_only_real_addresses_count_as_published(api, keys, platform, url):
    tid = ready(api, keys)
    run()
    api("POST", f"/publish/tasks/{tid}/result", "ed", 409, json={"result": "published", "url": url})
    api("POST", "/publish", "ed", 409, json={"draft_id": "d1", "channel": "官网", "published_url": url, "owner": "ed"})
    assert task(tid)["status"] == "in_review" and not col("publish_records").count_documents({})


def test_unclear_one_waits_for_a_person(api, keys, platform):
    platform.replies[BJH] = (500, b"")
    tid = ready(api, keys)
    run()
    skip_gap()
    platform.replies[BJH] = (200, {"errno": 0, "data": {"article_id": "9"}})
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "not_sent"})
    assert task(tid)["status"] == "waiting" and len(platform.received) == 1
    run()
    assert (task(tid)["status"], task(tid)["attempt"], len(platform.received)) == ("in_review", 2, 2)
    log = col("audit_logs").find_one({"action": "publish_result", "target": tid, "detail.result": "not_sent"})
    assert log["actor"]["username"] == "ed" and log["detail"]["before"] == "unknown"


def test_unclear_one_that_was_in_fact_sent(api, keys, platform):
    platform.replies[BJH] = (500, b"")
    tid = ready(api, keys)
    run()
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "published", "url": ARTICLE_URL})
    run(3)
    assert task(tid)["status"] == "published" and len(platform.received) == 1 and col("publish_records").count_documents({}) == 1


def test_platform_review_not_passed(api, keys, platform):
    tid = ready(api, keys)
    run()
    api("POST", f"/publish/tasks/{tid}/result", "ed", 409, json={"result": "not_sent"})  # 平台收下了，不能当成没发
    api("POST", f"/publish/tasks/{tid}/result", "ed", 409, json={"result": "rejected"})  # 要写原因
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "rejected", "note": "平台说配图不清楚"})
    assert task(tid)["status"] == "failed" and "配图" in task(tid)["reason"]


@pytest.mark.parametrize("status,allowed", [
    ("waiting", {"published", "cancelled"}), ("sending", set()), ("draft_box", {"published", "rejected"}), ("in_review", {"published", "rejected"}),
    ("published", {"published"}), ("failed", {"published", "not_sent", "cancelled"}), ("unknown", {"published", "not_sent"}), ("cancelled", set())])
def test_what_people_can_choose_in_each_state(api, keys, status, allowed):
    tid = ready(api, keys)
    for result in ("published", "not_sent", "rejected", "cancelled"):
        col("publish_tasks").update_one({}, {"$set": {"status": status}})
        want = 200 if result in allowed else 409
        api("POST", f"/publish/tasks/{tid}/result", "ed", want, json={"result": result, "url": ARTICLE_URL, "note": "原因"})
    [t] = [t for t in api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]]
    col("publish_tasks").update_one({}, {"$set": {"status": status}})
    [t] = api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]
    assert set(t["choices"]) == allowed and t["status_label"]


def test_own_site_is_registered_by_hand_after_the_same_choices(api):
    draft()
    body = {"draft_id": "d1", "channel": "官网", "published_url": "https://yunshan.example/a", "owner": "ed"}
    assert "广告" in api("POST", "/publish", "ed", 409, json=body)["detail"]
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    r = api("POST", "/publish", "ed", json=body)
    assert (r["question_id"], r["site"], r["info"]["ai_label"], r["content"]) == ("q1", "yunshan.example", "text", TEXT)


# ---- 占位部署不算已发布 ----

def test_placeholder_deploy_is_not_published(api):
    draft()
    r = api("POST", "/deploy?draft_id=d1", "ed")
    assert r["published"] is False and "dryrun" not in str(r.get("published_url"))
    assert not col("publish_records").count_documents({}) and api("GET", f"/publish?product_id={PID}", "ed") == []


def test_placeholder_records_left_from_before_are_not_shown(api):
    old = {"record_id": "old", "draft_id": "d1", "channel": "dryrun", "published_url": "dryrun://published/d1", "published_at": NOW, **P}
    col("publish_records").insert_one(old)
    assert api("GET", f"/publish?product_id={PID}", "ed") == []


# ---- 保存三年 ----

def test_records_are_kept_for_three_years_even_when_the_brand_is_purged(api, keys, platform):
    tid = ready(api, keys)
    run()
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "published", "url": ARTICLE_URL})
    long_ago = datetime.now(timezone.utc) - timedelta(days=3 * 366 + 1)
    col("publish_records").insert_one({"record_id": "pub-old", "published_at": long_ago, **P})
    col("publish_tasks").insert_one({"task_id": "pt-old", "draft_id": "d0", "rev": 1, "account_id": "x", "created_at": long_ago, "updated_at": long_ago, **P})
    purge_product(PID)
    assert [r["task_id"] for r in col("publish_records").find({})] == [tid]
    assert [t["task_id"] for t in col("publish_tasks").find({})] == [tid]
    assert not col("channel_accounts").count_documents({}) and not col("content_drafts").count_documents({})


def test_record_deleted_by_hand_stays_in_the_database(api, keys, platform):
    tid = ready(api, keys)
    run()
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "published", "url": ARTICLE_URL})
    [r] = api("GET", f"/publish?product_id={PID}", "ed")
    api("DELETE", f"/publish/{r['record_id']}?product_id={PID}", "ed")
    assert api("GET", f"/publish?product_id={PID}", "ed") == [] and col("publish_records").count_documents({}) == 1


# ---- 页面 ----

def test_board_says_where_each_draft_went_and_who_is_next(api, keys, platform):
    tid = ready(api, keys)
    draft("d2", reviewed=False)
    b = api("GET", f"/publish/board?product_id={PID}", "op")
    by = {d["draft_id"]: d for d in b["drafts"]}
    assert by["d1"]["block"] == "" and by["d1"]["info"]["is_ad"] is False and "审核" in by["d2"]["block"]
    assert not {"body_paragraphs", "reviews"} & set(by["d1"])
    [t] = b["tasks"]
    assert (t["task_id"], t["title"], t["platform_label"], t["account"], t["status"]) == (tid, TEXT["title"], "百家号", "云杉官方", "waiting")
    assert b["worker_alive"] is False and "content" not in t and "lease_owner" not in t
    platform.replies[BJH] = (500, b"")
    run()
    [t] = api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]
    assert t["next"]["who"] == "编辑" and "先到平台" in t["next"]["what"]
    assert {p["key"]: p["way"] for p in b["platforms"]} == {
        "baijiahao": "direct", "weixin": "draft_box", "wordpress": "direct", "webhook": "direct", **dict.fromkeys(("zhihu", "sohu", "wangyi", "toutiao", "xiaohongshu", "douyin", "smzdm"), "manual")}


# ---- 不做的事 ----

def test_there_is_no_like_or_outside_comment_feature():
    """回复自己内容下的评论在 /replies，有哪些接口由 test_replies.py 逐个列出。别处不能有评论的接口。"""
    paths = [p.lower() for p in app.openapi()["paths"]]
    assert not [p for p in paths for w in ("like", "favorite", "favourite", "follow", "send_all", "batch_send", "hide") if w in p]
    assert not [p for p in paths if ("comment" in p or "reply" in p) and not p.startswith("/api/replies/")]


def test_code_never_calls_the_publish_or_comment_interfaces():
    from pathlib import Path
    text = "".join(p.read_text(encoding="utf-8") for p in Path(base.__file__).parent.glob("*.py"))
    for word in ("freepublish", "mass/", "comment", "playwright", "republish"):
        assert word not in text, word


def test_worker_loop_also_publishes(api, keys, platform, monkeypatch):
    """接进了执行进程的循环；发布出错不能连累采集。"""
    from geo.jobs import worker
    tid = ready(api, keys)

    class Stop(BaseException):
        pass

    def stop(*a):
        raise Stop
    monkeypatch.setattr(worker, "work_once", stop)
    with pytest.raises(Stop):
        worker.run_forever()
    assert task(tid)["status"] == "in_review"
    monkeypatch.setattr(sender, "_expire", lambda: 1 / 0)
    assert sender.publish_once("w1") is False


def test_new_platform_is_one_file(tmp_path, monkeypatch):
    (tmp_path / "newone.py").write_text(
        "from geo.publish.platforms.base import Platform\nPLATFORMS = [Platform(key='newone', label='新平台', way='manual')]\n", encoding="utf-8")
    monkeypatch.setattr(platforms, "__path__", [*platforms.__path__, str(tmp_path)])
    assert platforms.find_all()["newone"].label == "新平台"


def test_cover_is_fetched_from_public_addresses_only():
    from geo.diagnosis.fetch import fetch_image
    assert "内部网络" in fetch_image("http://127.0.0.1/x.jpg").error and "内部网络" in fetch_image("http://169.254.169.254/x.jpg").error


@pytest.mark.parametrize("kind,size,error", [("image/png", 10, ""), ("text/html", 10, "图片"), ("image/svg+xml", 10, "图片"), ("image/jpeg", 3_000_000, "太大")])
def test_cover_must_be_a_picture_of_reasonable_size(monkeypatch, kind, size, error):
    from geo.diagnosis import fetch
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 443))])
    got = fetch.fetch_image("https://yunshan.example/c", httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"content-type": kind}, content=b"x" * size)))
    assert (error in got.error) if error else (got.error == "" and got.html == b"x" * size and got.kind == kind)
