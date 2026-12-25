"""采集前的预估：要问多少次、多久、多少钱、还剩多少次数。不准的地方写明是粗算，不知道就写未知。"""
from __future__ import annotations

from typing import Any

from ..collector import api_engines, doubao
from ..collector.platforms import API, AUTO, CHANNEL_LABELS, PLATFORMS, WEB, channel_of, platform_label
from ..db import col
from . import cost, machines, quota
from .store import PAUSE_REASONS, open_job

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
