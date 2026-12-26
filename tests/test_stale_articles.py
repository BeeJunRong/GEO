"""资料变了，提醒改已经发出去的文章（docs/29 §18）。网站是假的，品牌是虚构的。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from geo.content import stale
from geo.db import col
from geo.facts import store as facts
from geo.facts.versions import fact_marks
from geo.jobs import schedule
from tests.test_publish import PID, account, alerts, api, draft, keys, run, skip_gap, task  # noqa: F401
from tests.test_publish_site import queued, site, site_account  # noqa: F401
from tests.test_publish_update import again, rewrite, withdraw, wp  # noqa: F401

ME = {"username": "fr"}
WHO = {"username": "定时计划", "role": "system"}


@pytest.fixture()
def sent(api, keys, wp):  # noqa: F811
    """一篇引用了 f1 的文章已经在网站上。返回发布任务编号。"""
    tid = queued(api, keys)
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"source_url": "https://yunshan.example/spec", "fact_type": "spec"}})
    col("content_drafts").update_one({"draft_id": "d1"}, {"$set": {"reviews.fact.fact_marks": fact_marks([col("brand_facts").find_one({"fact_id": "f1"})])}})
    run()
    marks = fact_marks([col("brand_facts").find_one({"fact_id": "f1"})])
    col("publish_records").update_one({}, {"$set": {"reviews.fact.fact_marks": marks}})
    return tid


def rows(api, user="ed"):  # noqa: F811
    return api("GET", f"/publish/stale?product_id={PID}", user)["rows"]


def test_nothing_changed_means_nothing_listed(api, sent):  # noqa: F811
    assert rows(api) == []


def test_edited_fact_lists_the_article_with_both_texts(api, sent):  # noqa: F811
    was = col("brand_facts").find_one({"fact_id": "f1"})["fact"]
    facts.update_fact("f1", {"fact": "云杉水杯容量 450 毫升"}, ME)
    facts.update_fact("f1", {"fact": "云杉水杯容量 400 毫升"}, ME)
    (r,) = rows(api, "op")
    assert r["draft_id"] == "d1" and r["url"] and r["title"]
    assert r["changes"] == [{"fact_id": "f1", "why": "这条资料改过", "was": was, "now": "云杉水杯容量 400 毫升"}]


@pytest.mark.parametrize("change, why", [
    ({"deleted_at": datetime(2026, 12, 26, tzinfo=timezone.utc)}, "删掉了"), ({"resolved_by": "f2"}, "判了不用它"), ({"confirmed": False}, "没确认"),
    ({"triples": [{"value": "500", "valid_to": "2020-01-01"}], "triples_edited": {"by": "fr"}}, "")])
def test_fact_that_can_no_longer_be_used_is_said_plainly(api, sent, change, why):  # noqa: F811
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": change})
    (r,) = rows(api)
    assert why in r["changes"][0]["why"] and r["changes"][0]["was"].startswith("云杉水杯") or not why


def test_looked_at_and_kept_until_it_changes_again(api, sent):  # noqa: F811
    facts.update_fact("f1", {"fact": "云杉水杯容量 450 毫升"}, ME)
    rid = rows(api)[0]["record_id"]
    api("POST", f"/publish/records/{rid}/seen", "op", 403)
    api("POST", f"/publish/records/{rid}/seen", "out", 403)
    api("POST", f"/publish/records/{rid}/seen", "ed")
    assert rows(api) == []
    facts.update_fact("f1", {"fact": "云杉水杯容量 400 毫升"}, ME)
    assert rows(api)[0]["changes"][0]["was"] == "云杉水杯容量 450 毫升"


def test_changing_back_clears_it(api, sent):  # noqa: F811
    was = col("brand_facts").find_one({"fact_id": "f1"})["fact"]
    facts.update_fact("f1", {"fact": "云杉水杯容量 450 毫升"}, ME)
    facts.update_fact("f1", {"fact": was}, ME)
    assert rows(api) == []


def test_new_version_on_the_site_clears_it(api, sent, wp):  # noqa: F811
    facts.update_fact("f1", {"fact": "云杉水杯容量 450 毫升"}, ME)
    api("POST", f"/publish/records/{rows(api)[0]['record_id']}/seen", "ed")
    facts.update_fact("f1", {"fact": "云杉水杯容量 400 毫升"}, ME)
    rewrite(api, "云杉水杯容量 400 毫升。")
    again(api, sent)
    assert col("publish_records").find_one({})["rev"] == 2 and rows(api) == []


def test_withdrawn_article_is_not_listed(api, sent):  # noqa: F811
    facts.update_fact("f1", {"fact": "云杉水杯容量 450 毫升"}, ME)
    withdraw(api, sent)
    assert rows(api) == []


def test_one_task_a_brand_and_not_again_for_the_same_thing(api, sent):  # noqa: F811
    mine = lambda: list(col("tasks").find({"title": {"$regex": "资料变了"}}))  # noqa: E731
    stale.remind("2026-12-26", WHO)
    assert mine() == []
    facts.update_fact("f1", {"fact": "云杉水杯容量 450 毫升"}, ME)
    stale.remind("2026-12-26", WHO)
    stale.remind("2026-12-27", WHO)
    (t,) = mine()
    assert (t["kind"], t["due"], t["product_id"]) == ("page", "2026-12-26", PID)
    col("tasks").update_one({"task_id": t["task_id"]}, {"$set": {"status": "done"}})
    stale.remind("2026-12-28", WHO)
    assert len(mine()) == 1, "人处理过了，资料没有再变，不再提醒"
    facts.update_fact("f1", {"fact": "云杉水杯容量 400 毫升"}, ME)
    stale.remind("2026-12-29", WHO)
    assert len(mine()) == 2


def test_it_is_part_of_the_morning_reminder(monkeypatch):
    called = []
    monkeypatch.setattr(schedule.stale, "remind", lambda day, who: called.append(who["username"]))
    monkeypatch.setattr(schedule, "_now", lambda: datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc))
    schedule._remind()
    schedule._remind()
    assert called == ["定时计划"]


def test_other_brands_cannot_look(api, sent):  # noqa: F811
    api("GET", f"/publish/stale?product_id={PID}", "out", 403)
    api("GET", f"/publish/stale?product_id={PID}", "cl", 403)
