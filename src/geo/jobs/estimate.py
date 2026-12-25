"""采集前的预估：要问多少次、多久、多少钱、还剩多少次数。不准的地方写明是粗算，不知道就写未知。"""
from __future__ import annotations

from typing import Any

from ..collector import api_engines, doubao
from ..collector.platforms import API, AUTO, CHANNEL_LABELS, PLATFORMS, WEB, channel_of, platform_label
from ..db import col
from . import cost, machines, quota
from ..utils.soft_delete import live
from .store import PAUSE_REASONS, _pick_questions, open_job

GUESS_S = {WEB: 60.0, API: 30.0}  # 还没有实测记录时，每次提问按这么久粗算
HISTORY = 50


def _history(platform: str) -> list[dict[str, Any]]:
    return list(col("collect_tasks").find({"platform": platform, "status": "done", "manual": None},
                                          {"elapsed_s": 1, "cost": 1}).sort("finished_at", -1).limit(HISTORY))


def _duration(platform: str, total: int, past: list[dict[str, Any]]) -> tuple[int, str]:
    times = [t["elapsed_s"] for t in past if t.get("elapsed_s")]
    each = sum(times) / len(times) if times else GUESS_S[channel_of(platform)]
    if channel_of(platform) == WEB:
        each = max(quota.WEB_GAP_S, each)
    return round(each * total), "measured" if times else "guess"


def estimate(job: dict[str, Any]) -> dict[str, Any]:
    """problems 有内容就不能开始；notes 只是提醒。"""
    platform, total = job["platform"], job["total"]
    label, left, limit = platform_label(platform), quota.remaining(platform, job["product_id"]), quota.round_limit(platform)
    price, cap, past = cost.price(platform), cost.round_cap(), _history(platform)
    seconds, basis = _duration(platform, total, past)
    costs = [t["cost"] for t in past if t.get("cost") is not None]
    money = round(sum(costs) / len(costs) * total, 2) if costs and price else None

    problems, notes = [], []
    if platform not in AUTO:
        problems.append(f"{label}没有自动采集，请用「手动导入」")
    elif channel_of(platform) == WEB and (helpers := machines.serving(platform)):
        if not any(map(machines.online, helpers)):
            notes.append("采集机现在没有连上。可以先开始，任务会排队，等它连上就去问")
    elif channel_of(platform) == WEB and not doubao.has_browser():
        problems.append("这台机器不能采豆包：没有可用的浏览器。请管理员到「设置 › 公司和接口」登记一台采集机")
    if channel_of(platform) == API and not api_engines.has_key(platform):
        problems.append(f"没有填「{PLATFORMS[platform]['name']}」的接口密钥，不能开始。请管理员填到 .env 的 {api_engines.ENGINES[platform].key_env} 里，再重启服务")
    if not total:
        problems.append("这个题库里没有可以采集的问句")
    if (before := quota.asked_before(job, planned=True)) + total > limit:
        more = "；填好价格和费用上限后，单轮可以到 625 次" if limit == quota.ROUND_MAX_NO_CAP else ""
        already = f"这一轮各平台合计已经占了 {before} 次，" if before else ""
        problems.append(f"单轮最多问 {limit} 次，{already}这次要问 {total} 次，请减少次数或范围{more}")
    if open_job(job["product_id"], platform):
        problems.append(f"{label}已经有一个采集任务没结束，请先等它完成，或者取消它")
    if stop := quota.blocked(job):
        problems.append(PAUSE_REASONS[stop])
    elif total > min(left.values()):
        when = "明天" if left["day"] <= left["month"] else "下个月"
        notes.append(f"现在只剩 {min(left.values())} 次，问满会自动暂停，{when}再点「继续」")
    if money is not None and cap is not None and money > cap:
        problems.append(f"预估费用 {money} 元，超过每轮上限 {cap:g} 元")
    if channel_of(platform) == WEB:
        notes.append("采集时要有人在场，处理登录和验证码")
    return {
        "job_id": job["job_id"], "version": job["question_set_version"], "scope": job["scope"],
        "platform": platform, "platform_label": label, "channel_label": CHANNEL_LABELS[channel_of(platform)],
        "questions": len(job["questions"]), "repeats": job["repeats"], "total": total,
        "duration_s": seconds, "duration_basis": basis, "cost": money,
        "remaining": left, "round_limit": limit, "problems": problems, "notes": notes,
    }


def four_weeks(product_id: str) -> dict[str, Any]:
    """按现在开着的定时计划，算普通的一周、有全量的一周和四周各要问多少次。四周是 3 个普通周加 1 个全量周。只算不排队。"""
    plans = list(col("schedules").find(live({"product_id": product_id, "kind": "collect", "on": True})))
    size = {s: len(_pick_questions("formal", product_id, s, None)) for s in {p["scope"] for p in plans}}
    out = []
    for name in dict.fromkeys(p["platform"] for p in plans):
        mine = [p for p in plans if p["platform"] == name]
        asks = lambda p: size[p["scope"]] * p["repeats"]  # noqa: E731
        monthly = sum(asks(p) for p in mine if p["every"] == "month")
        full = any(p["every"] == "month" and p["scope"] == "standard" for p in mine)
        daily = 7 * sum(asks(p) for p in mine if p["every"] == "day")
        weekly = sum(asks(p) for p in mine if p["every"] == "week")
        replaced = sum(asks(p) for p in mine if p["every"] == "week" and p["scope"] == "priority") if full else 0
        ordinary, busy = daily + weekly, daily + weekly - replaced + monthly
        out.append({"platform": name, "label": platform_label(name), "priority_week": ordinary, "full_week": busy, "four_weeks": 3 * ordinary + busy,
                    "month_cap": quota.monthly_cap(name, product_id), "day_limit": quota._day_limit(name), "biggest": max(map(asks, mine))})
    total = {k: sum(p[k] for p in out) for k in ("priority_week", "full_week", "four_weeks")}
    warnings = [f"{p['label']}一次要问 {p['biggest']} 次，每天最多 {p['day_limit']} 次，问满后会暂停，要有人第二天到「监测 › 采集」点「继续」" for p in out if p["biggest"] > p["day_limit"]]
    warnings += [f"{p['label']}四周要问 {p['four_weeks']} 次，月额度只有 {p['month_cap']} 次" for p in out if p["four_weeks"] > p["month_cap"]]
    if total["four_weeks"] > quota.PER_MONTH:
        warnings.append(f"四周合计超过每月总上限 {quota.PER_MONTH} 次")
    if out and (limit := min(quota.round_limit(p["platform"]) for p in out)) < sum(p["biggest"] for p in out):
        warnings.append(f"各渠道一轮合计 {sum(p['biggest'] for p in out)} 次，超过单轮上限 {limit} 次，排在后面的渠道到时会问不了")
    return {**total, "platforms": out, "warnings": warnings}
