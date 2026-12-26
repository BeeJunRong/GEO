"""发到自己的官网：WordPress 和通用接收接口（docs/29 §11）。网站是本机的假服务器，账号和密钥都是虚构的。

没有在真网站上测过。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from geo.db import col
from geo.publish import web
from tests.test_publish import CONSENT, INFO, NOW, PID, account, alerts, api, draft, everything, keys, run, skip_gap, task  # noqa: F401

SITE = "https://yunshan.example"
WP_KEYS = {"username": "geo-writer", "app_password": "FAKE wp app pass do not leak"}
HOOK_KEYS = {"secret": "FAKE-hook-secret-do-not-leak"}
POSTS = "/wp-json/wp/v2/posts"
ME = "/wp-json/wp/v2/users/me"
HOOK = "/geo/receive"
LINK = f"{SITE}/geo-d1-v1/"
PLAIN = {**INFO, "cover_url": ""}  # 封面、分类、标签在 test_publish_extras.py 里测


@pytest.fixture()
def site(monkeypatch):
    """假网站。replies[(方法, 路径)] 是 (状态码, 内容) 或返回它的函数。网址写 https 域名，实际连到本机。"""
    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            u = urlsplit(self.path)
            self.server.received.append(SimpleNamespace(method=self.command, path=u.path, target=self.path, query=parse_qs(u.query),
                                                        headers=dict(self.headers), body=body))
            reply = self.server.replies[(self.command, u.path)]
            status, out = reply() if callable(reply) else reply
            out = out if isinstance(out, bytes) else json.dumps(out, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(out)))
            if status in (301, 302):
                self.send_header("Location", "/moved")
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_DELETE = _serve

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    srv.received = []
    srv.replies = {
        ("GET", POSTS): (200, []),
        ("POST", POSTS): (201, {"id": 77, "link": LINK, "status": "publish"}),
        ("GET", ME): (200, {"id": 3, "name": "geo-writer", "capabilities": {"publish_posts": True, "upload_files": True}}),
        ("POST", HOOK): (200, {"url": LINK, "id": "n-1"}),
    }
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(web, "_checked", lambda url: (httpx.URL(url).copy_with(scheme="http", host="127.0.0.1", port=srv.server_port), httpx.URL(url)))
    yield srv
    srv.shutdown()
    srv.server_close()


def site_account(api, keys, kind="wordpress", mine=None, **more):
    url = SITE if kind == "wordpress" else SITE + HOOK
    aid = account(api, keys, kind, enabled=False, origin_url=more.pop("origin_url", url), **more)
    keys(**{aid: mine or (WP_KEYS if kind == "wordpress" else HOOK_KEYS)})
    api("POST", f"/publish/accounts/{aid}/state", "op", json={"enabled": True})
    return aid


def queued(api, keys, kind="wordpress", **more):
    """审过的稿、选好标识、官网账号启用，点了发布。返回任务编号。"""
    draft()
    aid = site_account(api, keys, kind, **more)
    api("PUT", "/publish/drafts/d1/info", "ed", json=PLAIN)
    return api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]


def due():
    """不等退避时间了。"""
    col("publish_tasks").update_many({}, {"$set": {"retry_at": NOW - timedelta(minutes=1)}})
    skip_gap()


def posts(site):
    return [r for r in site.received if r.method == "POST"]


# ---- WordPress ----

def test_wordpress_publishes_and_registers_the_address(api, keys, site, caplog, capfd):
    tid = queued(api, keys)
    run()
    t = task(tid)
    assert (t["status"], t["published_url"], t["platform_ref"]) == ("published", LINK, "77")
    rec = col("publish_records").find_one({"record_id": f"pub-{tid}"})
    assert rec["published_url"] == LINK and rec["owner"] == "系统" and rec["site"] == "yunshan.example"
    look, send = site.received
    assert look.method == "GET" and look.query["slug"] == ["geo-d1-v1"] and "draft" in look.query["status"][0]
    got = json.loads(send.body)
    assert got["slug"] == "geo-d1-v1" and got["status"] == "publish" and got["title"] == "云杉水杯能装多少水"
    assert got["content"].startswith("<p>云杉水杯容量 500 毫升。</p>") and "&lt;2 升&gt;" in got["content"] and "AI 辅助生成" in got["content"]
    assert send.headers["Host"] == "yunshan.example"
    assert base64.b64decode(send.headers["Authorization"].split()[1]).decode() == f"{WP_KEYS['username']}:{WP_KEYS['app_password']}"
    assert WP_KEYS["app_password"] not in everything(caplog, capfd)


def test_wordpress_does_not_post_again_when_the_article_is_already_there(api, keys, site):
    site.replies[("GET", POSTS)] = (200, [{"id": 70, "slug": "geo-d1-v1", "link": LINK, "status": "publish"}])
    tid = queued(api, keys)
    run()
    assert task(tid)["status"] == "published" and task(tid)["platform_ref"] == "70" and not posts(site)


def test_wordpress_that_only_saves_a_pending_post_leaves_it_to_a_person(api, keys, site):
    site.replies[("POST", POSTS)] = (201, {"id": 78, "link": f"{SITE}/?p=78", "status": "pending"})
    tid = queued(api, keys)
    run()
    assert task(tid)["status"] == "draft_box" and not task(tid).get("published_url")
    assert not col("publish_records").count_documents({})


@pytest.mark.parametrize("status", [401, 403, 429])
def test_refused_login_stops_the_account(api, keys, site, alerts, status, caplog, capfd):
    site.replies[("GET", POSTS)] = (status, {"code": "rest_forbidden"})
    tid = queued(api, keys)
    run(2)
    assert task(tid)["status"] == "failed" and str(status) in task(tid)["reason"]
    assert not col("channel_accounts").find_one({})["enabled"] and alerts and len(site.received) == 1
    assert WP_KEYS["app_password"] not in everything(caplog, capfd)


@pytest.mark.parametrize("status,body", [(400, {}), (404, {}), (422, {}), (302, b"")])
def test_clear_refusal_is_not_retried(api, keys, site, status, body):
    site.replies[("GET", POSTS)] = (status, body)
    tid = queued(api, keys)
    run(2)
    assert task(tid)["status"] == "failed" and len(site.received) == 1 and col("channel_accounts").find_one({})["enabled"]


# ---- 重试 ----

def test_server_error_waits_longer_each_time_then_asks_a_person(api, keys, site, alerts):
    site.replies[("POST", POSTS)] = (503, b"busy")
    tid = queued(api, keys)
    waits = []
    for n in range(1, 5):
        run()
        t = task(tid)
        assert (t["status"], t["retries"]) == ("waiting", n)
        waits.append(round((t["retry_at"] - t["updated_at"]).total_seconds()))
        run()  # 没到时间，不发
        assert len(posts(site)) == n
        due()
    assert waits == [60, 120, 240, 480] and not alerts
    run()
    assert task(tid)["status"] == "unknown" and len(posts(site)) == 5 and len(alerts) == 1
    assert col("channel_accounts").find_one({})["day_used"] == 1, "没有结果的那次才算一篇"


def test_waiting_to_retry_is_shown_on_the_page(api, keys, site):
    site.replies[("POST", POSTS)] = (500, b"")
    queued(api, keys)
    run()
    t = api("GET", "/publish/board", "ed", params={"product_id": PID})["tasks"][0]
    assert t["next"]["who"] == "系统" and "再试" in t["next"]["what"] and "500" in t["reason"]


def test_retry_succeeds_after_the_site_comes_back(api, keys, site):
    site.replies[("POST", POSTS)] = (502, b"")
    tid = queued(api, keys)
    run()
    site.replies[("POST", POSTS)] = (201, {"id": 77, "link": LINK, "status": "publish"})
    due()
    run()
    assert task(tid)["status"] == "published" and col("channel_accounts").find_one({})["day_used"] == 1


def test_never_reaching_the_site_ends_as_failed(api, keys, site, monkeypatch):
    monkeypatch.setattr(web, "_checked", lambda url: (httpx.URL("http://127.0.0.1:1/"), httpx.URL(url)))
    tid = queued(api, keys)
    for _ in range(5):
        run()
        due()
    assert task(tid)["status"] == "failed" and "连不上" in task(tid)["reason"]


def test_sending_again_by_hand_starts_the_count_over(api, keys, site):
    site.replies[("POST", POSTS)] = (500, b"")
    tid = queued(api, keys)
    for _ in range(5):
        run()
        due()
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "not_sent"})
    assert not task(tid).get("retries") and not task(tid).get("retry_at")


def test_checks_run_again_before_a_retry(api, keys, site):
    site.replies[("POST", POSTS)] = (500, b"")
    tid = queued(api, keys)
    run()
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"fact": "云杉水杯容量 450 毫升"}})
    due()
    run()
    assert task(tid)["status"] == "failed" and len(posts(site)) == 1


# ---- 通用接收接口 ----

def signed(req, secret=HOOK_KEYS["secret"]):
    h = req.headers
    text = "\n".join(["POST", req.target, h["X-GEO-Timestamp"], h["X-GEO-Nonce"], h["X-GEO-Idempotency-Key"], hashlib.sha256(req.body).hexdigest()])
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()


def test_receiver_gets_a_signed_article(api, keys, site, caplog, capfd):
    tid = queued(api, keys, "webhook")
    run()
    assert task(tid)["status"] == "published" and task(tid)["published_url"] == LINK and task(tid)["platform_ref"] == "n-1"
    (req,) = site.received
    assert req.headers["X-GEO-Signature"] == signed(req) and req.headers["X-GEO-Idempotency-Key"] == tid
    assert abs(int(req.headers["X-GEO-Timestamp"]) - NOW.timestamp()) < 600
    got = json.loads(req.body)
    assert got["event"] == "article.publish" and got["article"]["id"] == "d1" and got["article"]["rev"] == 1
    assert got["article"]["paragraphs"][0] == "云杉水杯容量 500 毫升。" and got["article"]["html"].startswith("<p>")
    ld = got["article"]["jsonld"]
    assert ld["@type"] == "Article" and ld["headline"] == "云杉水杯能装多少水" and ld["author"]["name"] == "云杉" and len(ld["datePublished"]) == 10
    assert got["article"]["ai_used"] is True and got["article"]["is_ad"] is False
    assert HOOK_KEYS["secret"] not in everything(caplog, capfd)


def test_retries_keep_the_same_idempotency_key_and_a_new_nonce(api, keys, site):
    site.replies[("POST", HOOK)] = (500, b"")
    queued(api, keys, "webhook")
    run()
    due()
    run()
    a, b = site.received
    assert a.headers["X-GEO-Idempotency-Key"] == b.headers["X-GEO-Idempotency-Key"]
    assert a.headers["X-GEO-Nonce"] != b.headers["X-GEO-Nonce"]


@pytest.mark.parametrize("body", [{}, b"ok", {"url": "javascript:alert(1)"}, b""])
def test_receiver_without_a_usable_address_waits_for_a_person(api, keys, site, body):
    site.replies[("POST", HOOK)] = (202, body)
    tid = queued(api, keys, "webhook")
    run()
    assert task(tid)["status"] == "in_review" and not task(tid).get("published_url")


# ---- 账号 ----

@pytest.mark.parametrize("kind", ["wordpress", "webhook"])
def test_site_address_must_be_https(api, keys, kind):
    body = {"product_id": PID, "platform": kind, "name": "官网", "per_day": 2, "gap_minutes": 1}
    for bad in ("http://yunshan.example/", ""):
        assert "https" in api("POST", "/publish/accounts", "op", 422, json={**body, "origin_url": bad})["detail"]


def test_internal_addresses_are_never_connected(api, keys):
    tid = queued(api, keys, origin_url="https://127.0.0.1")
    run()
    assert task(tid)["status"] == "failed" and "内部网络" in task(tid)["reason"]


def test_official_site_has_no_platform_label(api, keys):
    draft()
    aid = site_account(api, keys)
    api("PUT", "/publish/drafts/d1/info", "ed", json={**INFO, "ai_label": "platform"})
    assert "正文" in api("POST", "/publish/tasks", "ed", 409, json={"draft_id": "d1", "rev": 1, "account_id": aid})["detail"]


def test_official_site_may_publish_by_itself(api, keys, site):
    aid = site_account(api, keys)
    api("PUT", f"/publish/accounts/{aid}", "op", json={"auto": True})
    draft(at=datetime.now(timezone.utc) + timedelta(minutes=5))  # 要晚于上一行打开自动发；NOW 是开始跑测试时的，跑得慢就过期了
    api("PUT", "/publish/drafts/d1/info", "ed", json=PLAIN)
    run()
    assert col("publish_tasks").find_one({})["status"] == "published"


@pytest.mark.parametrize("kind", ["wordpress", "webhook"])
def test_connection_can_be_tried_before_enabling(api, keys, site, kind):
    aid = account(api, keys, kind, enabled=False, origin_url=SITE if kind == "wordpress" else SITE + HOOK)
    keys(**{aid: WP_KEYS if kind == "wordpress" else HOOK_KEYS})
    assert "连通" in api("POST", f"/publish/accounts/{aid}/check", "op")["message"]
    if kind == "webhook":
        assert json.loads(site.received[0].body)["event"] == "health.check" and site.received[0].headers["X-GEO-Signature"] == signed(site.received[0])
    api("POST", f"/publish/accounts/{aid}/check", "ed", 403)


def test_failed_connection_says_why_without_the_key(api, keys, site):
    site.replies[("GET", ME)] = (401, {"message": WP_KEYS["app_password"]})
    aid = site_account(api, keys)
    detail = api("POST", f"/publish/accounts/{aid}/check", "op", 409)["detail"]
    assert "401" in detail and WP_KEYS["app_password"] not in detail
    assert col("channel_accounts").find_one({})["enabled"], "只是试一下，不停账号"


def test_wordpress_user_without_the_right_to_publish_is_told(api, keys, site):
    site.replies[("GET", ME)] = (200, {"id": 3, "capabilities": {"edit_posts": True}})
    aid = site_account(api, keys)
    assert "发布" in api("POST", f"/publish/accounts/{aid}/check", "op", 409)["detail"]


def test_platforms_without_a_check_say_so(api, keys):
    aid = account(api, keys)
    api("POST", f"/publish/accounts/{aid}/check", "op", 409)
    listed = {p["key"]: p for p in api("GET", "/publish/board", "op", params={"product_id": PID})["platforms"]}
    assert listed["wordpress"]["can_check"] and not listed["baijiahao"]["can_check"] and "网站" in listed["wordpress"]["origin_label"]


def test_cancelled_then_sent_again_starts_fresh(api, keys, site):
    site.replies[("POST", POSTS)] = (500, b"")
    tid = queued(api, keys)
    run()
    aid = task(tid)["account_id"]
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "cancelled"})
    api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})
    assert task(tid)["status"] == "waiting" and not task(tid).get("retries") and not task(tid).get("retry_at") and not task(tid).get("maybe_sent")
