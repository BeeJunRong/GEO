"""采集限额（ADR-006）。所有产品合计；一天和一个月都按北京时间算。

计数放在数据库里，用一次原子更新完成「没到上限才加一」，几个进程同时跑也不会超。
按发出去的提问算，失败的也算：平台那边已经收到了。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ..collector.platforms import WEB, channel_of
from ..db import col
from . import cost

BEIJING = timezone(timedelta(hours=8))
WEB_PER_DAY = 100       # 每个账号；现在一个网页平台只有一个登录账号
API_PER_DAY = 300       # 每个引擎
PER_MONTH = 2500        # 全部平台合计
ROUND_MAX = 625
ROUND_MAX_NO_CAP = 250  # 费用上限没填好之前
WEB_GAP_S = 20          # 网页两次提问至少隔这么久


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _keys(platform: str) -> tuple[str, str]:
    t = _now().astimezone(BEIJING)
    return f"day:{platform}:{t:%Y-%m-%d}", f"month:{t:%Y-%m}"


def _day_limit(platform: str) -> int:
    return WEB_PER_DAY if channel_of(platform) == WEB else API_PER_DAY


def _add_one(key: str, limit: int) -> bool:
    limits = col("collect_limits")
    limits.update_one({"_id": key}, {"$setOnInsert": {"n": 0}}, upsert=True)
    return limits.update_one({"_id": key, "n": {"$lt": limit}}, {"$inc": {"n": 1}}).modified_count == 1


def _used(key: str) -> int:
    return (col("collect_limits").find_one({"_id": key}) or {}).get("n", 0)


def take(platform: str) -> str | None:
    """占用一次提问。成功返回 None；到上限时返回 quota_day 或 quota_month，不占用。"""
    day, month = _keys(platform)
    if not _add_one(day, _day_limit(platform)):
        return "quota_day"
    if not _add_one(month, PER_MONTH):
        col("collect_limits").update_one({"_id": day}, {"$inc": {"n": -1}})
        return "quota_month"
    return None


def give_back(platform: str) -> None:
    """占用之后没有真的发出去，退回来。"""
    for key in _keys(platform):
        col("collect_limits").update_one({"_id": key, "n": {"$gt": 0}}, {"$inc": {"n": -1}})


def remaining(platform: str) -> dict[str, int]:
    day, month = _keys(platform)
    return {"day": max(0, _day_limit(platform) - _used(day)), "month": max(0, PER_MONTH - _used(month))}


def mark_sent(platform: str) -> None:
    """问题真正发出去时记一下时间。间隔从这时算，不能从打开页面算：页面有时快有时慢。"""
    col("collect_limits").update_one({"_id": f"last:{platform}"}, {"$set": {"at": _now()}}, upsert=True)


def web_gap(platform: str) -> float:
    """离上次提问还差多少秒才够间隔。"""
    last = col("collect_limits").find_one({"_id": f"last:{platform}"})
    if not last:
        return 0
    passed = (_now() - last["at"].replace(tzinfo=timezone.utc)).total_seconds()
    return max(0, WEB_GAP_S - passed)


def round_limit(platform: str) -> int:
    """单轮最多问几次。费用上限要两个都填、并且有价格，才管得住；网页没有接口费。"""
    capped = cost.round_cap() is not None and cost.month_cap() is not None
    return ROUND_MAX if capped and (channel_of(platform) == WEB or cost.price(platform)) else ROUND_MAX_NO_CAP


def _same_round(job: dict[str, Any]) -> dict[str, Any]:
    """同一轮的查询条件。命令行可以往一轮里补采，所以一轮可能有几个任务，上限要合起来算。"""
    return {k: job[k] for k in ("product_id", "platform", "question_set_version", "collect_round")}


def asked_before(job: dict[str, Any]) -> int:
    """这一轮里，别的任务已经问过几次。还没定轮次的是新的一轮。"""
    if not job["collect_round"]:
        return 0
    others = {**_same_round(job), "job_id": {"$ne": job["job_id"]}}
    return sum(j["asked"] for j in col("collect_jobs").find(others, {"asked": 1}))


def _spent(query: dict[str, Any]) -> float:
    return sum(t["cost"] for t in col("collect_tasks").find({**query, "cost": {"$ne": None}}, {"cost": 1}))


def over_cost(job: dict[str, Any]) -> str | None:
    """费用到了上限时返回 cost_round 或 cost_month。"""
    cap = cost.round_cap()
    if cap is not None and job["collect_round"] and _spent(_same_round(job)) >= cap:
        return "cost_round"
    cap = cost.month_cap()
    if cap is not None:
        month = _now().astimezone(BEIJING).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if _spent({"finished_at": {"$gte": month.astimezone(timezone.utc)}}) >= cap:
            return "cost_month"
    return None


def blocked(job: dict[str, Any]) -> str | None:
    """现在能不能开始问：不能时返回原因，不占用次数。"""
    left = remaining(job["platform"])
    return ("quota_month" if not left["month"] else "quota_day" if not left["day"] else over_cost(job))
