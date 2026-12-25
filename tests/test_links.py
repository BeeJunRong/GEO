"""链接库：登记、收集、查能不能打开、给稿子推荐、随稿发到官网（docs/29 §12）。网页是假的，品牌是虚构的。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from geo.db import col
from geo.diagnosis.fetch import Page
from geo.publish import links
from tests.test_publish import INFO, NOW, PID, account, alerts, api, draft, keys, run, skip_gap, task  # noqa: F401
from tests.test_publish_site import HOOK, PLAIN, POSTS, SITE, site, site_account  # noqa: F401

CUP = f"{SITE}/cup"


@pytest.fixture()
def pages(monkeypatch):
    """假网页：网址 -> Page。没写的都打得开。"""
    found, asked = {}, []

    def get(url, **_):
        asked.append(url)
        return found.get(url) or Page(url, 200, b"ok", kind="text/html")
    monkeypatch.setattr(links.fetch, "fetch_page", get)
    found["asked"] = asked
    return found


def add(api, url=CUP, title="云杉水杯", keywords=("水杯",), want=200, user="ed"):  # noqa: F811
    return api("POST", "/publish/links", user, want, json={"product_id": PID, "url": url, "title": title, "keywords": list(keywords)})


def listed(api, user="ed"):  # noqa: F811
    return api("GET", "/publish/links", user, params={"product_id": PID})["links"]


# ---- 登记 ----

def test_add_change_and_delete(api, pages):  # noqa: F811
    lid = add(api, keywords=[" 水杯 ", "水杯", ""])["link_id"]
    [one] = listed(api)
    assert (one["url"], one["title"], one["keywords"], one["state"]) == (CUP, "云杉水杯", ["水杯"], "ok")
    api("PUT", f"/publish/links/{lid}", "op", json={"title": "云杉大水杯", "keywords": ["喝水"], "enabled": False})
    assert (listed(api)[0]["title"], listed(api)[0]["enabled"]) == ("云杉大水杯", False)
    api("DELETE", f"/publish/links/{lid}", "ed")
    assert listed(api) == []
    assert add(api)["link_id"] == lid and listed(api)[0]["enabled"], "删了可以重新加"


@pytest.mark.parametrize("url", ["", "javascript:alert(1)", "ftp://a.example/x", "https://u:p@a.example/"])
def test_bad_addresses_are_refused(api, pages, url):  # noqa: F811
    add(api, url=url, want=422)


def test_same_address_twice_is_refused(api, pages):  # noqa: F811
    add(api)
    assert "已经有了" in add(api, url=CUP + "/", want=409)["detail"]


def test_other_brands_and_other_roles_are_kept_out(api, pages):  # noqa: F811
    lid = add(api)["link_id"]
    for user in ("out", "outop"):
        api("PUT", f"/publish/links/{lid}", user, 403, json={"title": "x"})
        api("DELETE", f"/publish/links/{lid}", user, 403)
        api("POST", f"/publish/links/{lid}/check", user, 403)
    for user in ("cl", "an", "fr"):
        api("GET", "/publish/links", user, 403, params={"product_id": PID})


# ---- 收集 ----

def test_collects_our_articles_and_the_pages_of_our_site_once(api, pages):  # noqa: F811
    col("products").update_one({"product_id": PID}, {"$set": {"domains": ["yunshan.example"]}})
    page = {"error": "", "noindex": False, "title": "关于我们"}
    col("site_checks").insert_one({"product_id": PID, "at": NOW, "pages": [
        {**page, "url": f"{SITE}/about"}, {**page, "url": f"{SITE}/hidden", "noindex": True}, {**page, "url": f"{SITE}/gone", "error": "网站返回 404"}]})
    for url, title in ((f"{SITE}/geo-1", "水杯怎么选"), ("https://zhihu.example/p/1", "知乎上的")):
        col("publish_records").insert_one({"record_id": url, "product_id": PID, "published_url": url, "published_at": NOW, "channel": "x", "content": {"title": title}})
    assert api("POST", "/publish/links/import", "ed", json={"product_id": PID})["added"] == 2
    assert {(x["url"], x["title"]) for x in listed(api)} == {(f"{SITE}/about", "关于我们"), (f"{SITE}/geo-1", "水杯怎么选")}
    gone = next(x for x in listed(api) if x["title"] == "关于我们")
    api("DELETE", f"/publish/links/{gone['link_id']}", "ed")
    assert api("POST", "/publish/links/import", "ed", json={"product_id": PID})["added"] == 0, "人删掉的不再收回来"


# ---- 查能不能打开 ----

@pytest.mark.parametrize("page,state", [(Page(CUP, 404), "dead"), (Page(CUP, 410), "dead"), (Page(CUP, 403), "unsure"), (Page(CUP, error="没能连上这个网址"), "unsure"),
                                        (Page(CUP, 200, b"x", kind="text/html"), "ok")])
def test_state_of_a_link(api, pages, page, state):  # noqa: F811
    pages[CUP] = page
    add(api)
    assert listed(api)[0]["state"] == state


def test_worker_looks_again_once_a_day(api, pages):  # noqa: F811
    add(api)
    assert links.check_one() is False, "刚查过"
    col("link_pool").update_many({}, {"$set": {"checked_at": datetime.now(timezone.utc) - timedelta(days=2)}})
    pages[CUP] = Page(CUP, 404)
    assert links.check_one() is True and links.check_one() is False
    assert listed(api)[0]["state"] == "dead"


# ---- 推荐 ----

def test_suggestions_put_matching_links_first_and_leave_out_unusable_ones(api, pages):  # noqa: F811
    draft()
    add(api, f"{SITE}/tea", "泡茶", ["茶叶"])
    add(api, CUP, "云杉水杯", ["水杯", "喝水"])
    off = add(api, f"{SITE}/off", "停用的水杯", ["水杯"])["link_id"]
    api("PUT", f"/publish/links/{off}", "ed", json={"enabled": False})
    pages[f"{SITE}/dead"] = Page("x", 404)
    add(api, f"{SITE}/dead", "打不开的水杯", ["水杯"])
    col("publish_records").insert_one({"record_id": "r", "product_id": PID, "draft_id": "d1", "published_url": f"{SITE}/self", "published_at": NOW, "channel": "x"})
    add(api, f"{SITE}/self", "这篇自己", ["水杯"])
    got = api("GET", "/publish/drafts/d1/links", "ed")["links"]
    assert [(x["title"], x["hits"]) for x in got] == [("云杉水杯", ["水杯"]), ("泡茶", [])]


# ---- 随稿发出 ----

def send(api, keys, kind, link_ids, want=200):  # noqa: F811
    draft()
    aid = site_account(api, keys, kind) if kind in ("wordpress", "webhook") else account(api, keys, kind)
    api("PUT", "/publish/drafts/d1/info", "ed", json=PLAIN)
    return api("POST", "/publish/tasks", "ed", want, json={"draft_id": "d1", "rev": 1, "account_id": aid, "link_ids": link_ids})


def test_chosen_links_follow_the_article(api, keys, site, pages):  # noqa: F811
    ids = [add(api, title="杯子<b>")["link_id"], add(api, f"{SITE}/a?x=1&y=2", "第二")["link_id"]]
    tid = send(api, keys, "wordpress", ids)["task_id"]
    run()
    html = json.loads(site.received[-1].body)["content"]
    assert html.endswith(f'<h2>相关阅读</h2><ul><li><a href="{CUP}">杯子&lt;b&gt;</a></li><li><a href="{SITE}/a?x=1&amp;y=2">第二</a></li></ul>')
    assert html.index("AI 辅助生成") < html.index("相关阅读")
    assert [x["url"] for x in col("publish_records").find_one({"task_id": tid})["links"]] == [CUP, f"{SITE}/a?x=1&y=2"]


def test_receiver_gets_links_as_data_too(api, keys, site, pages):  # noqa: F811
    send(api, keys, "webhook", [add(api)["link_id"]])
    run()
    article = json.loads(site.received[0].body)["article"]
    assert article["links"] == [{"title": "云杉水杯", "url": CUP}] and "相关阅读" in article["html"]


def test_link_that_broke_while_waiting_is_dropped(api, keys, site, pages):  # noqa: F811
    send(api, keys, "webhook", [add(api)["link_id"]])
    col("link_pool").update_many({}, {"$set": {"state": "dead"}})
    run()
    article = json.loads(site.received[0].body)["article"]
    assert article["links"] == [] and "相关阅读" not in article["html"]


def test_links_only_go_to_our_own_site(api, keys, pages):  # noqa: F811
    assert "官网" in send(api, keys, "baijiahao", [add(api)["link_id"]], 409)["detail"]


def test_unknown_dead_or_too_many_links_are_refused(api, keys, pages):  # noqa: F811
    send(api, keys, "wordpress", ["lk-nothing"], 409)
    pages[CUP] = Page(CUP, 404)
    dead = add(api)["link_id"]
    aid = col("channel_accounts").find_one({})["account_id"]
    body = {"draft_id": "d1", "rev": 1, "account_id": aid}
    api("POST", "/publish/tasks", "ed", 409, json={**body, "link_ids": [dead]})
    api("POST", "/publish/tasks", "ed", 422, json={**body, "link_ids": ["x"] * 7})
    assert not col("publish_tasks").count_documents({})


def test_worker_rests_between_links(monkeypatch):
    """闲着时一次只查一条，查完照样歇，不连着敲客户的网站。"""
    from geo.jobs import worker

    class Stop(BaseException):
        pass
    done = []

    def rest(_):
        done.append("歇")
        if len(done) >= 4:
            raise Stop
    monkeypatch.setattr(worker, "work_once", lambda *a: False)
    monkeypatch.setattr(worker.sender, "publish_once", lambda *a: False)

    def look():
        done.append("查")
        if done[-2:] == ["查", "查"]:
            raise Stop
        return True
    monkeypatch.setattr(worker.links, "check_one", look)
    monkeypatch.setattr(worker.time, "sleep", rest)
    with pytest.raises(Stop):
        worker.run_forever()
    assert done == ["查", "歇", "查", "歇"]
