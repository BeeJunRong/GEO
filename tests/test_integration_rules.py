"""几块代码合起来之后才成立的规则：单轮合计、只采了一半的轮次、改角色立刻生效。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from geo.auth.sessions import create_session, get_session
from geo.db import col
from geo.jobs import quota
from geo.utils.snapshots import latest_round

NOW = datetime(2026, 12, 22, 4, 0, tzinfo=timezone.utc)
BASE = {"product_id": "p1", "question_set_version": "formal"}


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(quota, "_now", lambda: NOW)


def _job(jid, platform, rnd, asked, days_ago=0, total=None, is_open=False, status="done"):
    doc = {**BASE, "job_id": jid, "platform": platform, "collect_round": rnd, "asked": asked, "status": status,
           "total": total or asked, "confirmed_at": NOW - timedelta(days=days_ago)}
    if is_open:
        doc["open_key"] = f"p1:{platform}"
    col("collect_jobs").insert_one(doc)
    return doc


def test_round_limit_adds_up_all_platforms():
    _job("a", "doubao", 4, 125, days_ago=2)
    _job("old", "doubao", 3, 125, days_ago=3)       # 只算最近的一轮
    _job("b", "qwen_api", 1, 30, total=50, is_open=True, status="running")
    _job("other", "qwen_api", 9, 99, days_ago=8)    # 太久了，不算同一轮
    new = {**BASE, "job_id": "c", "platform": "deepseek_api", "collect_round": None}
    assert quota.asked_before(new) == 125 + 30
    assert quota.asked_before(new, planned=True) == 125 + 50


def test_new_round_on_the_same_platform_starts_over():
    _job("a", "doubao", 1, 200)
    assert quota.asked_before({**BASE, "job_id": "b", "platform": "doubao", "collect_round": 2}) == 0
    assert quota.asked_before({**BASE, "job_id": "b", "platform": "doubao", "collect_round": 1}) == 200


def test_round_cost_cap_adds_up_all_platforms(monkeypatch):
    monkeypatch.setattr(quota.cost, "round_cap", lambda: 1.0)
    monkeypatch.setattr(quota.cost, "month_cap", lambda: None)
    _job("a", "qwen_api", 1, 5)
    col("collect_tasks").insert_one({**BASE, "platform": "qwen_api", "collect_round": 1, "cost": 1.2})
    job = {**BASE, "job_id": "b", "platform": "deepseek_api", "collect_round": 1}
    assert quota.over_cost(job) == "cost_round"


@pytest.mark.parametrize("statuses,expected", [
    (["running"], 1), (["paused"], 1), (["cancelled"], 1),
    (["done"], 2), (["failed"], 2),           # failed：回答采到了，只是报表没出来
    (["done", "cancelled"], 2),               # 往采完的一轮里补采，后来取消
    (["done", "running"], 1), ([], 2),
])
def test_half_collected_round_is_not_the_latest(statuses, expected):
    for rnd in (1, 2):
        col("eval_snapshots").insert_one({**BASE, "platform": "doubao", "collect_round": rnd, "raw_answer_full": "x"})
    for i, s in enumerate(statuses):
        _job(f"j{i}", "doubao", 2, 1, status=s)
    assert latest_round("formal", "doubao", "p1") == expected


def test_only_a_half_round_is_still_shown():
    col("eval_snapshots").insert_one({**BASE, "platform": "doubao", "collect_round": 1, "raw_answer_full": "x"})
    _job("j", "doubao", 1, 1, status="cancelled")
    assert latest_round("formal", "doubao", "p1") == 1


def test_role_change_takes_effect_at_once():
    col("users").insert_one({"user_id": "u1", "username": "甲", "role": "operator"})
    token = create_session({"user_id": "u1", "role": "operator"})
    col("users").update_one({"user_id": "u1"}, {"$set": {"role": "client"}})
    assert get_session(token)["role"] == "client"
