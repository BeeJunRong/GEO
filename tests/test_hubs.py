"""专题：把发在官网的同一主题的文章收成一页，改了就更新原来那一页，到期提醒看一看（docs/29 §14）。网站是假的，品牌是虚构的。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from geo.content import hubs
from geo.db import col
from geo.jobs import schedule
from tests.test_publish import INFO, NOW, PID, account, alerts, api, draft, keys, run, skip_gap, task  # noqa: F401
from tests.test_publish_site import HOOK, PLAIN, POSTS, SITE, posts, site, site_account  # noqa: F401

BODY = {"title": "水杯怎么选", "summary": "选水杯先看容量。", "body_paragraphs": ["选水杯先看容量，再看好不好洗。云杉水杯容量 500 毫升。"], "record_ids": ["r1", "r2"], "every": 30}


@pytest.fixture(autouse=True)
def articles(api):  # noqa: F811
    for n, at in (("1", 5), ("2", 4)):
        article(n, at)
    col("publish_records").insert_one({"record_id": "r-zhihu", "product_id": PID, "platform": "zhihu", "channel": "知乎", "published_url": "https://zhihu.com/a/1",
                                       "published_at": NOW, "content": {"title": "知乎上的", "summary": "", "body_paragraphs": []}})


def article(n, days_ago=0, **more):
    col("publish_records").insert_one({
        "record_id": f"r{n}", "product_id": PID, "platform": "wordpress", "channel": "官网（WordPress）", "published_url": f"{SITE}/a{n}",
        "published_at": NOW - timedelta(days=days_ago), "content": {"title": f"第 {n} 篇<b>", "summary": f"说第 {n} 件事。", "body_paragraphs": ["……"]}, **more})


def make(api, want=200, user="ed", **more):  # noqa: F811
    r = api("POST", "/hubs", user, want, json={"product_id": PID, **BODY, **more})
    return r["draft_id"] if want == 200 else r["detail"]


def change(api, hid, rev, want=200, **more):  # noqa: F811
    return api("PUT", f"/hubs/{hid}", "ed", want, json={**BODY, "rev": rev, **more})


def board(api, user="ed"):  # noqa: F811
    return api("GET", "/hubs", user, params={"product_id": PID})


def reviewed(api, hid, rev=1, info=PLAIN):  # noqa: F811
    api("POST", f"/content/drafts/{hid}/review", "ed", json={"kind": "editor", "ok": True, "rev": rev})
    api("POST", f"/content/drafts/{hid}/review", "fr", json={"kind": "fact", "ok": True, "rev": rev})
    api("PUT", f"/publish/drafts/{hid}/info", "ed", json={**info, "rev": rev, "ai_used": False, "ai_label": None})


def send(api, hid, aid, rev=1, want=200):  # noqa: F811
    return api("POST", "/publish/tasks", "ed", want, json={"draft_id": hid, "rev": rev, "account_id": aid})


# ---- 建和改 ----

def test_only_articles_on_our_own_site_can_be_chosen(api):  # noqa: F811
    assert [a["record_id"] for a in board(api)["articles"]] == ["r2", "r1"]
    assert "没有" in make(api, 422, record_ids=["r1", "r-zhihu"])
    assert "2 到" in make(api, 422, record_ids=["r1"])
    make(api, 422, title=" ")
    make(api, 422, body_paragraphs=[])
    make(api, 422, every=7)
    assert not col("content_drafts").count_documents({})


def test_articles_on_a_registered_domain_count_too(api):  # noqa: F811
    col("products").update_one({"product_id": PID}, {"$set": {"domains": ["yunshan.example"]}})
    article("3", platform=None, channel="官网")
    assert "r3" in [a["record_id"] for a in board(api)["articles"]]


def test_new_hub_waits_for_two_reviews(api):  # noqa: F811
    hid = make(api)
    [h] = board(api)["hubs"]
    assert (h["draft_id"], h["rev"], [x["record_id"] for x in h["items"]]) == (hid, 1, ["r1", "r2"]) and "还差" in h["block"]
    d = api("GET", f"/content/drafts/{hid}", "fr")
    assert d["kind"] == "hub" and [x["title"] for x in d["items"]] == ["第 1 篇<b>", "第 2 篇<b>"]
    assert [f["fact_id"] for f in d["facts"]] == ["f1"], "写到的数字是哪条事实的，要记下来给审核的人看"


def test_numbers_without_a_source_are_refused(api):  # noqa: F811
    assert "800" in make(api, 422, body_paragraphs=["云杉水杯容量 800 毫升。"])


def test_any_change_needs_a_new_review_but_the_interval_does_not(api):  # noqa: F811
    hid = make(api)
    reviewed(api, hid)
    change(api, hid, 1, every=60)
    [h] = board(api)["hubs"]
    assert h["rev"] == 1 and not h["block"] and h["every"] == 60
    change(api, hid, 1, record_ids=["r2", "r1"])
    [h] = board(api)["hubs"]
    assert h["rev"] == 2 and h["block"] and [x["record_id"] for x in h["items"]] == ["r2", "r1"]
    change(api, hid, 1, 409, title="别人刚改过")


def test_changed_fact_asks_for_another_look(api):  # noqa: F811
    hid = make(api)
    reviewed(api, hid)
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"fact": "云杉水杯容量 450 毫升"}})
    assert "事实" in board(api)["hubs"][0]["block"]


def test_hub_is_changed_on_its_own_page_only(api):  # noqa: F811
    hid = make(api)
    r = api("PUT", f"/content/drafts/{hid}", "ed", 409, json={"rev": 1, "title": "x", "summary": "", "body_paragraphs": ["y"]})
    assert "专题" in r["detail"]
    draft("d9")
    change(api, "d9", 1, 404)


def test_roles_and_other_brands(api):  # noqa: F811
    hid = make(api)
    make(api, 403, "op")
    make(api, 403, "out")
    assert board(api, "op")["hubs"]
    api("GET", "/hubs", "cl", 403, params={"product_id": PID})
    api("PUT", f"/hubs/{hid}", "out", 403, json={**BODY, "rev": 1})
    api("POST", f"/hubs/{hid}/seen", "out", 403)


# ---- 发出去 ----

def test_hub_goes_to_the_site_and_later_changes_the_same_page(api, keys, site):  # noqa: F811
    hid = make(api)
    reviewed(api, hid)
    aid = site_account(api, keys)
    site.replies[("POST", POSTS)] = (201, {"id": 88, "link": f"{SITE}/geo-{hid}/", "status": "publish"})
    tid = send(api, hid, aid)["task_id"]
    run()
    assert task(tid)["status"] == "published"
    got = json.loads(posts(site)[-1].body)
    assert got["slug"] == f"geo-{hid}" and f'<h2><a href="{SITE}/a1">第 1 篇&lt;b&gt;</a></h2><p>说第 1 件事。</p>' in got["content"]
    assert got["content"].index("选水杯先看容量") < got["content"].index("第 1 篇") < got["content"].index("第 2 篇")

    article("3")
    change(api, hid, 1, record_ids=["r1", "r2", "r3"])
    reviewed(api, hid, 2)
    site.replies |= {("GET", POSTS): (200, [{"id": 88, "slug": f"geo-{hid}", "link": f"{SITE}/geo-{hid}/", "status": "publish"}]),
                     ("POST", f"{POSTS}/88"): (200, {"id": 88, "link": f"{SITE}/geo-{hid}/", "status": "publish"})}
    skip_gap()
    tid = send(api, hid, aid, 2)["task_id"]
    run()
    assert task(tid)["status"] == "published" and posts(site)[-1].path == f"{POSTS}/88" and "第 3 篇" in json.loads(posts(site)[-1].body)["content"]
    [rec] = col("publish_records").find({"draft_id": hid})
    assert rec["rev"] == 2 and len(rec["content"]["items"]) == 3, "同一页只登记一条，两版的原文都在发布任务里"
    [h] = board(api)["hubs"]
    assert h["published"] == [{"url": f"{SITE}/geo-{hid}/", "rev": 2}] and hid not in str(board(api)["articles"])


def test_hub_only_goes_to_our_own_site(api, keys):  # noqa: F811
    hid = make(api)
    reviewed(api, hid, info=INFO)
    assert "官网" in send(api, hid, account(api, keys), want=409)["detail"]


def test_receiver_gets_a_different_event(api, keys, site):  # noqa: F811
    """接口要自己分得清：专题是更新原来那一页，不是再发一篇。"""
    hid = make(api)
    reviewed(api, hid)
    send(api, hid, site_account(api, keys, "webhook"))
    run()
    got = json.loads(site.received[-1].body)
    assert got["event"] == "topic.publish" and got["article"]["id"] == hid
    assert got["article"]["items"] == [{"title": f"第 {n} 篇<b>", "url": f"{SITE}/a{n}", "summary": f"说第 {n} 件事。"} for n in (1, 2)]
    ld = got["article"]["jsonld"]
    assert ld["@type"] == "CollectionPage" and [x["url"] for x in ld["hasPart"]] == [f"{SITE}/a1", f"{SITE}/a2"]


def test_article_taken_down_while_waiting_stops_the_hub(api, keys, site):  # noqa: F811
    hid = make(api)
    reviewed(api, hid)
    tid = send(api, hid, site_account(api, keys))["task_id"]
    col("publish_records").update_one({"record_id": "r1"}, {"$set": {"deleted_at": NOW}})
    run()
    assert task(tid)["status"] == "failed" and "第 1 篇" in task(tid)["reason"] and not posts(site)


# ---- 定期看一看 ----

def test_what_changed_since_the_last_look_is_listed(api):  # noqa: F811
    hid = make(api)
    assert board(api)["hubs"][0]["news"] == [] and not board(api)["hubs"][0]["due"]
    col("content_drafts").update_one({"draft_id": hid}, {"$set": {"checked_at": NOW - timedelta(days=31)}})
    article("3")
    col("publish_records").update_one({"record_id": "r1"}, {"$set": {"deleted_at": NOW}})
    [h] = board(api)["hubs"]
    assert h["due"] and len(h["news"]) == 2 and "第 3 篇" in h["news"][0] and "第 1 篇" in h["news"][1]
    api("POST", f"/hubs/{hid}/seen", "ed")
    [h] = board(api)["hubs"]
    assert not h["due"] and h["rev"] == 1


def test_due_hub_becomes_a_task_once(api, monkeypatch):  # noqa: F811
    morning = datetime(2030, 3, 13, 2, tzinfo=timezone.utc)
    now = [morning]
    monkeypatch.setattr(schedule, "_now", lambda: now[0])
    monkeypatch.setattr(schedule.notify, "send", lambda *a: True)
    hid = make(api)
    make(api, title="不用提醒的", every=0)
    for day in range(3):
        now[0] = morning + timedelta(days=day)
        schedule.run_due()
    [t] = col("tasks").find({})
    assert t["title"] == "看一看专题：水杯怎么选" and t["due"] == "2030-03-13" and t["kind"] == "page"
    assert hubs.HUB == col("content_drafts").find_one({"draft_id": hid})["kind"]
