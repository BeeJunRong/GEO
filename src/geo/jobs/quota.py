"""采集限额（docs/27 第 4 节）。所有产品合计；一天和一个月都按北京时间算。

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
ROUND_SPAN = timedelta(days=7)  # 几个平台相隔多久以内算同一轮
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


def monthly_cap(platform: str, product_id: str) -> int:
    doc = col("settings").find_one({"_id": f"collection_cap:{product_id}:{platform}"})
    return min(PER_MONTH, doc["limit"]) if doc else PER_MONTH


def _limits(platform: str, product_id: str | None) -> list[tuple[str, int]]:
    day, month = _keys(platform)
    limits = [(day, _day_limit(platform)), (month, PER_MONTH)]
    if product_id:
        limits.append((f"{month}:{product_id}:{platform}", monthly_cap(platform, product_id)))
    return limits


def _refund(keys: list[str]) -> None:
    for key in keys:
        col("collect_limits").update_one({"_id": key, "n": {"$gt": 0}}, {"$inc": {"n": -1}})


def take(platform: str, product_id: str | None = None) -> str | None:
    reserved = []
    for key, cap in _limits(platform, product_id):
        if not _add_one(key, cap):
            _refund(reserved)
            return "quota_month" if reserved else "quota_day"
        reserved.append(key)
    return None


def give_back(platform: str, product_id: str | None = None) -> None:
    _refund([key for key, _ in _limits(platform, product_id)])


def remaining(platform: str, product_id: str | None = None) -> dict[str, int]:
    day, *months = [max(0, cap - _used(key)) for key, cap in _limits(platform, product_id)]
    return {"day": day, "month": min(months)}


def mark_sent(platform: str, ago_s: float = 0) -> None:
    """问题真正发出去时记一下时间。间隔从这时算，不能从打开页面算：页面有时快有时慢。"""
    col("collect_limits").update_one({"_id": f"last:{platform}"}, {"$set": {"at": _now() - timedelta(seconds=ago_s)}}, upsert=True)


def web_gap(platform: str) -> float:
    """离上次提问还差多少秒才够间隔。"""
    last = col("collect_limits").find_one({"_id": f"last:{platform}"})
    if not last:
        return 0
    passed = (_now() - last["at"].replace(tzinfo=timezone.utc)).total_seconds()
    return max(0, WEB_GAP_S - passed)


def round_limit(platform: str) -> int:
    """单轮最多问几次，几个平台合计。费用上限要两个都填、并且有价格，才管得住；网页没有接口费。"""
    capped = cost.round_cap() is not None and cost.month_cap() is not None
    return ROUND_MAX if capped and (channel_of(platform) == WEB or cost.price(platform)) else ROUND_MAX_NO_CAP


def _this_round(job: dict[str, Any]) -> list[dict[str, Any]]:
    """和这个任务算同一轮的查询条件：自己平台的这一轮，加上别的平台 7 天内最近的一轮。

    单轮上限是几个平台合计的（docs/27 第 4 节）。各平台的轮次编号互不相干，所以别的平台按时间算。
    命令行可以往一轮里补采，所以一轮可能有几个任务。手动导入的没有提问，不算。
    """
    base = {k: job[k] for k in ("product_id", "question_set_version")}
    rounds = {job["platform"]: job["collect_round"]} if job["collect_round"] else {}
    for j in col("collect_jobs").find({**base, "kind": None, "manual": None, "platform": {"$ne": job["platform"]}, "$or": [
            {"confirmed_at": {"$gte": _now() - ROUND_SPAN}}, {"open_key": {"$ne": None}}]}):
        rounds[j["platform"]] = max(rounds.get(j["platform"], 0), j["collect_round"])
    return [{**base, "platform": p, "collect_round": r} for p, r in rounds.items()]


def asked_before(job: dict[str, Any], planned: bool = False) -> int:
    """这一轮里，别的任务已经问过几次。planned=True 时，没结束的任务按计划的次数算。"""
    if not (same := _this_round(job)):
        return 0
    others = col("collect_jobs").find({"$or": same, "job_id": {"$ne": job["job_id"]}},
                                      {"asked": 1, "total": 1, "open_key": 1})
    return sum(max(j["asked"], j["total"]) if planned and j.get("open_key") else j["asked"] for j in others)


def _spent(query: dict[str, Any]) -> float:
    return sum(t["cost"] for t in col("collect_tasks").find({**query, "cost": {"$ne": None}}, {"cost": 1}))


def over_cost(job: dict[str, Any]) -> str | None:
    """费用到了上限时返回 cost_round 或 cost_month。"""
    cap = cost.round_cap()
    if cap is not None and (same := _this_round(job)) and _spent({"$or": same}) >= cap:
        return "cost_round"
    cap = cost.month_cap()
    if cap is not None:
        month = _now().astimezone(BEIJING).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if _spent({"finished_at": {"$gte": month.astimezone(timezone.utc)}}) >= cap:
            return "cost_month"
    return None


def blocked(job: dict[str, Any]) -> str | None:
    """现在能不能开始问：不能时返回原因，不占用次数。"""
    left = remaining(job["platform"], job.get("product_id"))
    return ("quota_month" if not left["month"] else "quota_day" if not left["day"] else over_cost(job))
