"""浏览器助手：替人把备稿填进平台的编辑器，发布由人点（docs/29 §13）。品牌、账号都是虚构的。"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import helpers
from geo.db import col
from geo.publish.platforms import PLATFORMS
from tests.test_publish import INFO, NOW, PID, TEXT, account, alerts, api, draft, keys, run, task  # noqa: F401

HELPER = Path(__file__).resolve().parents[1] / "tools" / "browser-helper"


def connect(api, user="ed"):  # noqa: F811
    return api("POST", "/helpers", user, json={"name": "办公室的电脑"})


def call(token, method, path, want=200, **kw):
    r = TestClient(app).request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
    assert r.status_code == want, f"{r.status_code} {r.text}"
    return r.json()


def manual_task(api, keys, kind="zhihu", **more):  # noqa: F811
    draft()
    aid = account(api, keys, kind)
    api("PUT", "/publish/drafts/d1/info", "ed", json=INFO)
    return api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid, **more})["task_id"]


# ---- 连接 ----

def test_key_is_shown_once_and_only_its_hash_is_kept(api):  # noqa: F811
    made = connect(api)
    assert made["token"].startswith("geo-helper-") and made["token"] not in str(list(col("helpers").find())) + str(list(col("audit_logs").find()))
    [one] = api("GET", "/helpers", "ed")
    assert one["name"] == "办公室的电脑" and "token" not in one and "token_hash" not in one


def test_only_people_who_publish_can_connect(api):  # noqa: F811
    for user in ("op", "cl", "an", "fr"):
        api("POST", "/helpers", user, 403, json={"name": "x"})


def test_stopped_expired_or_demoted_helper_is_out(api):  # noqa: F811
    made = connect(api)
    call(made["token"], "GET", "/helper/tasks")
    call("geo-helper-wrong", "GET", "/helper/tasks", 401)
    call("", "GET", "/helper/tasks", 401)
    col("users").update_one({"user_id": "ed"}, {"$set": {"role": "operator"}})
    call(made["token"], "GET", "/helper/tasks", 401)
    col("users").update_one({"user_id": "ed"}, {"$set": {"role": "editor"}})
    col("helpers").update_many({}, {"$set": {"expires_at": NOW - timedelta(days=1)}})
    call(made["token"], "GET", "/helper/tasks", 401)
    again = connect(api)
    api("POST", f"/helpers/{again['helper_id']}/stop", "ed2", 404)  # 别人的停不了
    api("POST", f"/helpers/{again['helper_id']}/stop", "ed")
    call(again["token"], "GET", "/helper/tasks", 401)


def test_deleted_user_is_out(api):  # noqa: F811
    token = connect(api)["token"]
    col("users").update_one({"user_id": "ed"}, {"$set": {"deleted_at": NOW}})
    call(token, "GET", "/helper/tasks", 401)


def test_helper_key_opens_nothing_else_and_login_does_not_open_the_helper(api):  # noqa: F811
    token = connect(api)["token"]
    call(token, "GET", f"/publish/board?product_id={PID}", 401)
    call(token, "GET", "/helpers", 401)
    api("GET", "/helper/tasks", "ed", 401)


# ---- 领稿、填网址 ----

def test_lists_only_what_a_person_has_to_send_now(api, keys):  # noqa: F811
    tid = manual_task(api, keys)
    token = connect(api)["token"]
    [one] = call(token, "GET", "/helper/tasks")["tasks"]
    assert (one["task_id"], one["title"], one["platform_label"], one["account"], one["brand"], one["wait"]) == (tid, TEXT["title"], "知乎", "云杉官方", "云杉", "")
    api("PUT", f"/publish/tasks/{tid}/schedule", "ed", json={"not_before": "2099-01-01"})
    assert call(token, "GET", "/helper/tasks")["tasks"] == [], "没到日子"


def test_system_sent_platforms_are_not_listed(api, keys):  # noqa: F811
    manual_task(api, keys, "baijiahao")
    assert call(connect(api)["token"], "GET", "/helper/tasks")["tasks"] == []


def test_package_has_the_reviewed_text_and_where_it_goes(api, keys):  # noqa: F811
    tid = manual_task(api, keys)
    p = call(connect(api)["token"], "GET", f"/helper/tasks/{tid}")
    assert p["title"] == TEXT["title"] and p["paragraphs"][:2] == TEXT["body_paragraphs"] and p["body"] == "\n\n".join(p["paragraphs"])
    assert p["editor_url"] == "https://zhuanlan.zhihu.com/write" and p["hosts"] == ["zhihu.com"] and p["todo"]


def test_changed_fact_blocks_the_package(api, keys):  # noqa: F811
    tid = manual_task(api, keys)
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"fact": "云杉水杯容量 450 毫升"}})
    assert "不能发" in call(connect(api)["token"], "GET", f"/helper/tasks/{tid}", 409)["detail"]


def test_address_comes_back_and_is_registered(api, keys):  # noqa: F811
    tid = manual_task(api, keys)
    token = connect(api)["token"]
    call(token, "POST", f"/helper/tasks/{tid}/published", 422, json={"url": "https://other.example/p/1"})
    call(token, "POST", f"/helper/tasks/{tid}/published", 422, json={"url": "https://zhuanlan.zhihu.com/write"})
    call(token, "POST", f"/helper/tasks/{tid}/published", json={"url": "https://zhuanlan.zhihu.com/p/1"})
    assert task(tid)["status"] == "published" and col("publish_records").find_one({"task_id": tid})["owner"] == "ed"
    assert col("audit_logs").find_one({"action": "publish_result"})["actor"]["username"] == "ed"
    call(token, "POST", f"/helper/tasks/{tid}/published", 409, json={"url": "https://zhuanlan.zhihu.com/p/2"})


def test_other_brands_stay_closed(api, keys):  # noqa: F811
    tid = manual_task(api, keys)
    token = connect(api, "out")["token"]
    assert call(token, "GET", "/helper/tasks")["tasks"] == []
    call(token, "GET", f"/helper/tasks/{tid}", 403)
    call(token, "POST", f"/helper/tasks/{tid}/published", 403, json={"url": "https://zhuanlan.zhihu.com/p/1"})


# ---- 扩展本身 ----

def test_every_manual_platform_says_where_to_write():
    allowed = json.loads((HELPER / "manifest.json").read_text(encoding="utf-8"))["optional_host_permissions"]
    for p in PLATFORMS.values():
        if p.way == "manual":
            assert p.editor_url.startswith("https://") and p.hosts, p.key
            assert all(f"https://*.{h}/*" in allowed for h in p.hosts), p.key


def test_extension_asks_for_little_and_never_presses_publish():
    m = json.loads((HELPER / "manifest.json").read_text(encoding="utf-8"))
    assert m["manifest_version"] == 3 and set(m["permissions"]) == {"sidePanel", "storage", "scripting"}
    assert "host_permissions" not in m and "content_scripts" not in m, "装上以后不能自动读任何网页"
    fill = (HELPER / "fill.js").read_text(encoding="utf-8")
    assert not re.search(r"\.click\(|\.submit\(|requestSubmit|KeyboardEvent|MouseEvent|fetch\(|XMLHttpRequest|cookie|password", fill)
    code = "".join(p.read_text(encoding="utf-8") for p in HELPER.glob("*.js"))
    assert not re.search(r"chrome\.cookies|document\.cookie|innerHTML|eval\(|new Function", code)


def test_download_has_the_whole_extension(api):  # noqa: F811
    token = api("POST", "/helpers", "ed", json={"name": "x"}) and None  # noqa: F841  # 登录的人才能下载
    r = TestClient(app).get("/api/helpers/extension.zip")
    assert r.status_code == 401
    data = helpers.package()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        assert {"geo-browser-helper/manifest.json", "geo-browser-helper/panel.html", "geo-browser-helper/panel.js", "geo-browser-helper/fill.js"} <= names
        page = z.read("geo-browser-helper/panel.html").decode()
    assert all(f"geo-browser-helper/{x}" in names for x in re.findall(r'(?:src|href)="([\w.-]+)"', page))


@pytest.mark.parametrize("name", ["", " ", "x" * 41])
def test_name_is_needed(api, name):  # noqa: F811
    api("POST", "/helpers", "ed", 422, json={"name": name})


@pytest.mark.parametrize("platform,url,ok", [
    ("smzdm", "https://post.smzdm.com/p/a8x6zqg7/", True), ("smzdm", "https://post.smzdm.com/", False), ("smzdm", "https://post.smzdm.com/edit/a8x6zqg7", False),
    ("sohu", "https://www.sohu.com/a/123_456", True), ("sohu", "https://mp.sohu.com/mpfe/v4/contentManagement/first/page", False),
    ("wangyi", "https://www.163.com/dy/article/ABC.html", True), ("toutiao", "https://www.toutiao.com/article/7300000/", True),
    ("toutiao", "https://mp.toutiao.com/profile_v4/graphic/articles", False), ("xiaohongshu", "https://www.xiaohongshu.com/explore/66aa?xsec_token=x", True),
    ("zhihu", "https://zhuanlan.zhihu.com/p/1/edit", False), ("zhihu", "https://www.zhihu.com/", False), ("zhihu", "https://zhihu.com.evil.example/p/1", False)])
def test_tells_an_article_from_the_back_office(platform, url, ok):
    assert (PLATFORMS[platform].not_article(url) == "") is ok
