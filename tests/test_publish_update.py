"""改过的稿更新网站上原来那一篇，发过的能撤下（docs/29 §17）。网站是本机的假服务器，没有在真网站上测过。"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from geo.content import hubs
from geo.db import col
from geo.facts.versions import fact_marks
from geo.publish import records
from geo.work import topics
from tests.test_publish import NOW, PID, account, alerts, api, draft, keys, ready, run, skip_gap, task  # noqa: F401
from tests.test_publish_site import HOOK, LINK, PLAIN, POSTS, due, posts, queued, site, site_account  # noqa: F401


@pytest.fixture()
def wp(site):  # noqa: F811
    """记得住文章的假 WordPress。pages：编号 -> 文章。"""
    pages: dict[int, dict] = {}
    show = lambda p: {k: p[k] for k in ("id", "slug", "link", "status")}  # noqa: E731

    def find():
        want = site.received[-1].query["slug"][0].split(",")
        return 200, [show(p) for p in pages.values() if p["slug"] in want and p["status"] != "trash"]

    def add():
        body, no = json.loads(site.received[-1].body), 77 + len(pages)
        pages[no] = {**body, "id": no, "link": f"https://yunshan.example/{body['slug']}/"}
        for method in ("GET", "POST", "DELETE"):
            site.replies[(method, f"{POSTS}/{no}")] = lambda m=method: one(m, no)
        return 201, show(pages[no])

    def one(method, no):
        if no not in pages:
            return 404, {"code": "rest_post_invalid_id"}
        if method == "POST":
            pages[no].update(json.loads(site.received[-1].body))
        if method == "DELETE":
            pages[no].update(status="trash", slug=pages[no]["slug"] + "__trashed")
        return 200, show(pages[no])

    site.replies |= {("GET", POSTS): find, ("POST", POSTS): add}
    site.pages = pages
    return site


def rewrite(api, text="云杉水杯容量 500 毫升，通勤够用。", rev=2):  # noqa: F811
    """改稿、重新审好、重新选标识。"""
    at = NOW + timedelta(minutes=rev)
    marks = fact_marks(list(col("brand_facts").find({"fact_id": "f1"})))
    col("content_drafts").update_one({"draft_id": "d1"}, {"$set": {
        "rev": rev, "body_paragraphs": [text],
        "reviews": {"editor": {"by": "ed", "ok": True, "at": at}, "fact": {"by": "fr", "ok": True, "at": at, "fact_marks": marks}}}})
    api("PUT", "/publish/drafts/d1/info", "ed", json={**PLAIN, "rev": rev})


def again(api, tid, rev=2):  # noqa: F811
    """把新的一版发到同一个账号，返回新任务的编号。"""
    new = api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": rev, "account_id": task(tid)["account_id"]})["task_id"]
    skip_gap()
    run()
    return new


def withdraw(api, tid, want=200, user="ed", **more):  # noqa: F811
    return api("POST", f"/publish/tasks/{tid}/withdraw", user, want, json={"reason": "价格过期了", **more})


# ---- 改过再发 ----

def test_new_version_changes_the_same_page(api, keys, wp):  # noqa: F811
    first = queued(api, keys)
    run()
    rewrite(api)
    second = again(api, first)
    assert list(wp.pages) == [77] and "通勤够用" in wp.pages[77]["content"]
    assert wp.pages[77]["slug"] == "geo-d1-v1", "网址不变"
    assert task(second)["published_url"] == task(first)["published_url"]
    (rec,) = col("publish_records").find({})
    assert rec["rev"] == 2 and rec["task_id"] == second and rec["renewed_at"]
    assert task(first)["content"]["body_paragraphs"] != task(second)["content"]["body_paragraphs"], "以前那一版的原文留着"


def test_old_row_says_it_was_replaced_and_offers_nothing(api, keys, wp):  # noqa: F811
    first = queued(api, keys)
    run()
    rewrite(api)
    second = again(api, first)
    rows = {t["task_id"]: t for t in api("GET", f"/publish/board?product_id={PID}", "ed")["tasks"]}
    assert rows[first]["status_label"] == "已更新成第 2 版" and rows[first]["choices"] == [] and not rows[first]["can_withdraw"]
    assert rows[second]["can_withdraw"]
    assert "第 2 版" in withdraw(api, first, 409)["detail"]
    assert "第 2 版" in api("POST", f"/publish/tasks/{first}/result", "ed", 409, json={"result": "published", "url": "https://else.example/a"})["detail"]


def test_third_version_still_finds_the_page(api, keys, wp):  # noqa: F811
    first = queued(api, keys)
    run()
    rewrite(api)
    second = again(api, first)
    rewrite(api, "云杉水杯容量 500 毫升，出门带着刚好。", 3)
    again(api, second, 3)
    assert list(wp.pages) == [77] and "出门带着刚好" in wp.pages[77]["content"]
    assert col("publish_records").count_documents({}) == 1


def test_page_renamed_by_the_customer_is_found_by_number(api, keys, wp):  # noqa: F811
    first = queued(api, keys)
    run()
    wp.pages[77]["slug"] = "water-bottle"
    rewrite(api)
    again(api, first)
    assert list(wp.pages) == [77] and wp.pages[77]["slug"] == "water-bottle" and "通勤够用" in wp.pages[77]["content"]


@pytest.mark.parametrize("how", ["trash", "gone"])
def test_page_removed_by_the_customer_is_posted_anew(api, keys, wp, how):  # noqa: F811
    first = queued(api, keys)
    run()
    if how == "trash":
        wp.pages[77].update(status="trash", slug="geo-d1-v1__trashed")
    else:
        wp.pages[77]["slug"] = "x"
        wp.replies[("GET", f"{POSTS}/77")] = (404, {})
    rewrite(api)
    second = again(api, first)
    assert sorted(wp.pages) == [77, 78] and task(second)["published_url"].endswith("/geo-d1-v2/")


def test_update_that_timed_out_is_sent_to_the_same_page(api, keys, wp):  # noqa: F811
    first = queued(api, keys)
    run()
    good = wp.replies[("POST", f"{POSTS}/77")]
    wp.replies[("POST", f"{POSTS}/77")] = (503, b"")
    rewrite(api)
    second = again(api, first)
    assert task(second)["status"] == "waiting"
    wp.replies[("POST", f"{POSTS}/77")] = good
    due()
    run()
    assert task(second)["status"] == "published" and list(wp.pages) == [77]


def test_copy_platform_tells_where_the_old_one_is(api, keys):  # noqa: F811
    tid = ready(api, keys, "zhihu", cover_url="")
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "published", "url": "https://zhuanlan.zhihu.com/p/1"})
    rewrite(api)
    new = api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 2, "account_id": task(tid)["account_id"]})["task_id"]
    skip_gap()
    todo = "".join(api("GET", f"/publish/tasks/{new}/package", "ed")["todo"])
    assert "https://zhuanlan.zhihu.com/p/1" in todo and "不要再发一篇" in todo


# ---- 撤下 ----

def test_withdrawn_article_goes_to_the_trash_and_leaves_the_lists(api, keys, wp):  # noqa: F811
    tid = queued(api, keys)
    run()
    assert hubs.articles(PID)
    withdraw(api, tid)
    assert wp.pages[77]["status"] == "trash", "客户后悔了还能在网站后台恢复"
    assert "force" not in wp.received[-1].target
    t, (rec,) = task(tid), col("publish_records").find({})
    assert t["status"] == "withdrawn" and "价格过期了" in t["reason"]
    assert rec["withdrawn_at"] and rec["withdrawn_by"] == "ed" and rec["content"] and not rec.get("deleted_at"), "档案留着"
    assert not hubs.articles(PID) and hubs.gone([{"record_id": rec["record_id"], "title": "甲"}]) == ["甲"]
    assert not list(col("publish_records").find(records.standing({})))
    assert col("audit_logs").find_one({"action": "publish_withdrawn", "target": tid})


def test_withdrawn_article_can_be_published_again(api, keys, wp):  # noqa: F811
    tid = queued(api, keys)
    run()
    aid = task(tid)["account_id"]
    withdraw(api, tid)
    new = api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]
    skip_gap()
    run()
    assert new != tid and task(new)["status"] == "published" and sorted(wp.pages) == [77, 78]
    assert len(list(col("publish_records").find(records.standing({})))) == 1


def test_withdrawing_what_is_already_gone_counts_as_done(api, keys, wp):  # noqa: F811
    tid = queued(api, keys)
    run()
    wp.pages[77].update(status="trash", slug="geo-d1-v1__trashed")
    withdraw(api, tid)
    assert task(tid)["status"] == "withdrawn" and not [r for r in wp.received if r.method == "DELETE"]


@pytest.mark.parametrize("reply, said", [((403, {}), "不能删除"), ((401, {}), "拒绝"), ((500, b""), "出错"), ((200, {"ok": 1}), "看不懂")])
def test_failed_withdrawal_changes_nothing(api, keys, wp, reply, said):  # noqa: F811
    tid = queued(api, keys)
    run()
    wp.replies[("DELETE", f"{POSTS}/77")] = reply
    assert said in withdraw(api, tid, 409)["detail"]
    assert task(tid)["status"] == "published" and not col("publish_records").find_one({}).get("withdrawn_at")
    withdraw(api, tid, by_hand=True)
    assert task(tid)["status"] == "withdrawn"


def test_withdrawal_needs_a_reason_a_role_and_a_published_article(api, keys, wp):  # noqa: F811
    tid = queued(api, keys)
    assert "已经发布" in withdraw(api, tid, 409)["detail"]
    run()
    withdraw(api, tid, 422, reason="  ")
    for user in ("op", "fr", "an", "cl", "out"):
        withdraw(api, tid, 403, user)


def test_other_platforms_are_withdrawn_by_hand(api, keys):  # noqa: F811
    tid = ready(api, keys, "zhihu", cover_url="")
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "published", "url": "https://zhuanlan.zhihu.com/p/1"})
    assert "已经自己删掉了" in withdraw(api, tid, 409)["detail"]
    withdraw(api, tid, by_hand=True)
    assert task(tid)["status"] == "withdrawn"


def test_receiver_is_told_to_withdraw_and_has_to_say_so(api, keys, site):  # noqa: F811
    tid = queued(api, keys, "webhook")
    run()
    assert "没有说已经撤下" in withdraw(api, tid, 409)["detail"], "老接口不认识这一步，也会回 200"
    site.replies[("POST", HOOK)] = (200, {"withdrawn": True})
    withdraw(api, tid)
    got = json.loads(site.received[-1].body)
    assert got["event"] == "article.withdraw" and got["article"] == {"id": "d1", "rev": 1, "url": LINK}
    assert site.received[-1].headers["X-GEO-Idempotency-Key"] != tid


def test_receiver_that_answers_the_same_address_keeps_one_record(api, keys, site):  # noqa: F811
    first = queued(api, keys, "webhook")
    run()
    rewrite(api)
    again(api, first)
    (rec,) = col("publish_records").find({})
    assert rec["rev"] == 2 and task(first)["replaced_by"] == 2
