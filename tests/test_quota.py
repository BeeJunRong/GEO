"""采集限额：每天、每月按北京时间算，所有产品合计；费用上限。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from geo.db import col
from geo.jobs import cost, quota


@pytest.fixture()
def clock(monkeypatch):
    """可以拨动的时间，写的是 UTC。"""
    class Clock:
        now = datetime(2026, 12, 22, 4, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(quota, "_now", lambda: Clock.now)
    return Clock


def _use_up(platform, n):
    for _ in range(n):
        assert quota.take(platform) is None


# ---- 每天 ----
@pytest.mark.parametrize("platform,limit", [("doubao", 100), ("deepseek_api", 300), ("qwen_api", 300)])
def test_daily_limit_per_platform(clock, platform, limit):
    _use_up(platform, limit)
    assert quota.take(platform) == "quota_day"
    assert quota.remaining(platform)["day"] == 0
    assert quota.take("deepseek_api" if platform != "deepseek_api" else "qwen_api") is None  # 别的平台不受影响


def test_day_changes_at_beijing_midnight(clock):
    clock.now = datetime(2026, 12, 22, 15, 59, 59, tzinfo=timezone.utc)  # 北京 23:59:59
    _use_up("doubao", 100)
    assert quota.take("doubao") == "quota_day"
    clock.now = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)  # 北京次日 0 点
    assert quota.remaining("doubao")["day"] == 100
    assert quota.take("doubao") is None


def test_utc_midnight_is_not_a_new_day(clock):
    clock.now = datetime(2026, 12, 22, 23, 59, tzinfo=timezone.utc)
    _use_up("doubao", 100)
    clock.now = datetime(2026, 12, 23, 0, 1, tzinfo=timezone.utc)  # UTC 换了一天，北京还是同一天
    assert quota.take("doubao") == "quota_day"


# ---- 每月 ----
def test_monthly_limit_counts_all_platforms(clock, monkeypatch):
    monkeypatch.setattr(quota, "PER_MONTH", 5)
    _use_up("doubao", 2)
    _use_up("deepseek_api", 3)
    assert quota.take("qwen_api") == "quota_month"
    assert quota.remaining("qwen_api") == {"day": 300, "month": 0}  # 没问成的不占当天次数


def test_month_changes_at_beijing_midnight(clock, monkeypatch):
    monkeypatch.setattr(quota, "PER_MONTH", 2)
    clock.now = datetime(2026, 12, 31, 15, 59, tzinfo=timezone.utc)
    _use_up("qwen_api", 2)
    assert quota.take("qwen_api") == "quota_month"
    clock.now = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)  # 北京 2027-01-01
    assert quota.take("qwen_api") is None
    assert quota.remaining("qwen_api")["month"] == 1


def test_plan_numbers():
    assert (quota.WEB_PER_DAY, quota.API_PER_DAY, quota.PER_MONTH) == (100, 300, 2500)
    assert (quota.ROUND_MAX, quota.ROUND_MAX_NO_CAP, quota.WEB_GAP_S) == (625, 250, 20)


def test_give_back(clock):
    quota.take("qwen_api")
    quota.give_back("qwen_api")
    assert quota.remaining("qwen_api") == {"day": 300, "month": 2500}


# ---- 网页两次提问的间隔 ----
def test_web_gap_counts_from_last_question(clock):
    assert quota.web_gap("doubao") == 0
    quota.take("doubao")
    clock.now += timedelta(seconds=5)
    assert quota.web_gap("doubao") == 15
    clock.now += timedelta(seconds=30)
    assert quota.web_gap("doubao") == 0


# ---- 单轮上限和费用 ----
CAPS = {"COLLECT_COST_CAP_ROUND": "50", "COLLECT_COST_CAP_MONTH": "200"}


def _env(monkeypatch, **kw):
    for k, v in kw.items():
        monkeypatch.setenv(k, v)


def test_round_limit_needs_caps_and_price(monkeypatch):
    assert quota.round_limit("deepseek_api") == 250
    _env(monkeypatch, COLLECT_COST_CAP_ROUND="50")
    assert quota.round_limit("deepseek_api") == 250  # 只填了一个上限
    _env(monkeypatch, **CAPS)
    assert quota.round_limit("deepseek_api") == 250  # 没有价格，上限管不住
    _env(monkeypatch, COLLECT_PRICE_DEEPSEEK_API="2,8,0")
    assert quota.round_limit("deepseek_api") == 625
    assert quota.round_limit("doubao") == 625  # 网页没有接口费


def test_cost_is_unknown_without_price_or_usage(monkeypatch):
    usage = {"input_tokens": 500_000, "output_tokens": 100_000, "search_count": 2}
    assert cost.cost_of("deepseek_api", usage) is None
    _env(monkeypatch, COLLECT_PRICE_DEEPSEEK_API="2,8,4")
    assert cost.cost_of("deepseek_api", usage) == pytest.approx(1 + 0.8 + 0.008)
    assert cost.cost_of("deepseek_api", {**usage, "output_tokens": None}) is None
    assert cost.cost_of("deepseek_api", {}) is None


@pytest.mark.parametrize("bad", ["2", "2,8", "2,x,0", "2,8,0,1", "-1,8,0", "nan,8,0"])
def test_bad_price_is_reported(monkeypatch, bad):
    _env(monkeypatch, COLLECT_PRICE_QWEN_API=bad)
    with pytest.raises(cost.ConfigError, match="COLLECT_PRICE_QWEN_API"):
        cost.price("qwen_api")


def test_cost_caps_stop_the_round_and_the_month(monkeypatch, clock):
    _env(monkeypatch, COLLECT_PRICE_QWEN_API="2,8,3", COLLECT_COST_CAP_ROUND="1", COLLECT_COST_CAP_MONTH="3")
    task = {"platform": "qwen_api", "finished_at": clock.now}
    col("collect_tasks").insert_many([{**task, "task_id": "t1", "job_id": "j1", "cost": 0.6},
                                      {**task, "task_id": "t2", "job_id": "j2", "cost": 0.9}])
    assert quota.over_cost("j1") is None
    col("collect_tasks").insert_one({**task, "task_id": "t3", "job_id": "j1", "cost": 0.4})
    assert quota.over_cost("j1") == "cost_round"
    col("collect_tasks").insert_one({**task, "task_id": "t4", "job_id": "j3", "cost": 1.1})
    assert quota.over_cost("j2") == "cost_month"
    clock.now = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)  # 北京 1 月 1 日
    assert quota.over_cost("j2") is None
