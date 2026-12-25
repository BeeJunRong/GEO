"""一次写几篇、定时写稿：只排队出草稿，仍然要两个人审（docs/31 §3.2、§5.1）。不调用模型，品牌是虚构的。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from geo import notify
from geo.db import col
from geo.jobs import schedule, store
from geo.work import batch
from tests.test_insights import PID, library, put  # noqa: F401
from tests.test_work import api, fact, more  # noqa: F401

NOW = datetime(2030, 3, 13, 1, 30, tzinfo=timezone.utc)  # 北京时间周三 9:30


@pytest.fixture(autouse=True)
def env(monkeypatch):
    fact("星澜咖啡机水箱容量 1.5 升")
    store.ensure_indexes()
    st = SimpleNamespace(now=NOW, sent=[], alerts=[])
    monkeypatch.setattr(schedule, "_now", lambda: st.now)
    monkeypatch.setattr(schedule, "send_alert", lambda *a: st.alerts.append(a) or True)
    monkeypatch.setattr(notify, "send", lambda *a: st.sent.append(a) or True)
    monkeypatch.setattr("geo.content.generator.complete_json", lambda *a, **k: pytest.fail("只排队，不能调用模型"))
    return st


def write(api, ids, user="ed", want=200, fmt="qa"):  # noqa: F811
    r = api("POST", "/content/generate/batch", user, json={"product_id": PID, "question_ids": ids, "format": fmt})
    assert r.status_code == want, r.text
    return r.json()


def drafts():
    return list(col("content_drafts").find({}).sort("created_at", 1))


# ---- 一次写几篇 ----

def test_chosen_questions_are_queued_and_still_need_review(api):  # noqa: F811
    r = write(api, ["q1", "q2"])
    assert len(r["queued"]) == 2 and r["skipped"] == []
    assert [(d["question_id"], d["status"], d["format"], d["created_by"]) for d in drafts()] == [("q1", "queued", "qa", "ed"), ("q2", "queued", "qa", "ed")]
    assert not any(d.get("publishable") for d in drafts())
    assert col("audit_logs").count_documents({"action": "content_generated"}) == 2


def test_what_is_written_already_is_skipped_and_said(api):  # noqa: F811
    write(api, ["q1"])
    col("questions").update_one({"question_id": "q2"}, {"$set": {"is_control": True}})
    r = write(api, ["q1", "q2", "q-none", "q3"])
    assert len(r["queued"]) == 1 and len(drafts()) == 2
    why = {x["question_id"]: x["why"] for x in r["skipped"]}
    assert "已经有" in why["q1"] and "对照题" in why["q2"] and "没有这个" in why["q-none"]


def test_failed_one_can_be_written_again(api):  # noqa: F811
    write(api, ["q1"])
    col("content_drafts").update_one({}, {"$set": {"status": "failed"}, "$unset": {"open_key": ""}})
    assert len(write(api, ["q1"])["queued"]) == 1 and [d["status"] for d in drafts()] == ["queued"]


def test_limits_and_roles(api):  # noqa: F811
    write(api, [f"q{i}" for i in range(batch.MOST + 1)], want=422)
    write(api, [], want=422)
    write(api, ["q1"], user="op", want=403)
    write(api, ["q1"], user="other", want=403)
    assert not drafts()


# ---- 定时写 ----

def plan(api, user="ed", **more):  # noqa: F811
    return api("POST", "/schedules", user, json={"product_id": PID, "kind": "write", "every": "week", "at_day": 0, "hour": 8, "format": "qa", "count": 1, **more})


def due(env, days=7):
    env.now += timedelta(days=days)
    schedule.run_due()


def last(api):  # noqa: F811
    return api("GET", f"/schedules?product_id={PID}&kind=write", "ed").json()["plans"][0]["last"]


def test_plan_writes_the_most_needed_question_that_nobody_started(api, env):  # noqa: F811
    put("q1", "推荐星澜", rank=1, category="first")
    put("q2", "云杉不错")
    r = plan(api).json()
    assert r["title"] == "问答，每次 1 篇" and r["when"] == "每周周一 8 点"
    due(env)
    assert [(d["question_id"], d["created_by"]) for d in drafts()] == [("q2", "定时计划")]
    assert last(api)["ok"] and "1 篇" in last(api)["text"] and env.sent and "星澜" not in str(env.sent)


def test_plan_leaves_alone_brand_control_always_mentioned_and_started(api, env):  # noqa: F811
    """q1 次次都提到，q2 有人在写，q3 带品牌名：都不用写。"""
    put("q1", "推荐星澜", rank=1, category="first")
    write(api, ["q2"])
    plan(api, count=5)
    due(env)
    assert len(drafts()) == 1 and last(api)["ok"] and "没有要写的" in last(api)["text"] and not env.sent


def test_failed_question_is_not_tried_again_every_week(api, env):  # noqa: F811
    write(api, ["q1", "q2"])
    col("content_drafts").update_many({}, {"$set": {"status": "failed"}, "$unset": {"open_key": ""}})
    plan(api, count=5)
    due(env)
    assert {d["status"] for d in drafts()} == {"failed"}


def test_plan_stops_when_too_many_wait_for_review(api, env):  # noqa: F811
    """没人审就别接着写，免得一直花钱。"""
    col("content_drafts").insert_many([{"draft_id": f"w{i}", "product_id": PID, "question_id": f"x{i}", "format": "qa", "rev": 1, "status": "approved",
                                        "reviews": {}, "created_at": NOW} for i in range(batch.WAITING)])
    plan(api)
    due(env)
    assert len(drafts()) == batch.WAITING and last(api)["ok"] and "等审核" in last(api)["text"]


def test_no_facts_is_said_and_people_are_told(api, env):  # noqa: F811
    col("brand_facts").delete_many({})
    plan(api)
    due(env)
    assert not last(api)["ok"] and "资料" in last(api)["text"] and env.alerts
    assert not [d for d in drafts() if d["status"] == "queued"]


def test_who_can_plan_writing(api):  # noqa: F811
    """谁能写稿谁能定写稿的计划；采集和报告的计划还是运营管。"""
    assert plan(api, "op").status_code == 403 and plan(api, "sh").status_code == 403
    sid = plan(api).json()["schedule_id"]
    assert plan(api).status_code == 409 and plan(api, format="compare").status_code == 200
    assert plan(api, format="poem").status_code == 422 and plan(api, format="product", count=9).status_code == 422
    assert api("GET", f"/schedules?product_id={PID}&kind=write", "op").status_code == 403
    assert api("GET", f"/schedules?product_id={PID}&kind=collect", "ed").status_code == 403
    assert api("DELETE", f"/schedules/{sid}", "op").status_code == 403
    assert api("PUT", f"/schedules/{sid}", "ed", json={"on": False}).status_code == 200
    report = api("POST", "/schedules", "op", json={"product_id": PID, "kind": "report", "every": "week", "hour": 8}).json()["schedule_id"]
    assert api("DELETE", f"/schedules/{report}", "ed").status_code == 403
