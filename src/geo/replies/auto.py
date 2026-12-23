"""自动发送的开关、次数、时间和停止条件（docs/30 §7）。默认关，停了只能由人恢复。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import col
from ..jobs.quota import BEIJING
from ..publish.accounts import SYSTEM, BadInput, PublishError, _utc
from ..publish.platforms import PLATFORMS
from ..utils.soft_delete import audit
from . import kinds
from .kinds import AUTO, KINDS, LIMITS, conf


def now() -> datetime:
    return datetime.now(timezone.utc)


def today_start(at: datetime) -> datetime:
    return at.astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)


def sent_since(account_id: str, since: datetime, by_auto: bool, **more: Any) -> int:
    """从什么时候起发了几条。结果不明的也算；明确没发成的不算。"""
    return col("comments").count_documents({"account_id": account_id, "auto": by_auto, "sent_at": {"$gte": since},
                                            "status": {"$in": ["sending", "replied", "unknown"]}, **more})


# ---- 人改设置 ----

def save(account: dict[str, Any], read: bool | None, limits: dict[str, Any] | None, user: dict[str, Any]) -> None:
    change: dict[str, Any] = {}
    if read is not None:
        if read and not PLATFORMS[account["platform"]].reply_api:
            raise PublishError("这个平台没有官方的留言接口，评论要粘贴进来")
        change["replies.read"] = read
    if limits is not None:
        for k, v in limits.items():
            if k not in LIMITS or type(v) is not int or not LIMITS[k].low <= v <= LIMITS[k].high:
                raise BadInput(f"{LIMITS[k].label}：要在 {LIMITS[k].low} 到 {LIMITS[k].high} 之间" if k in LIMITS else f"没有「{k}」这一项")
        new = {**conf(account)["limits"], **limits}
        if new["start_hour"] >= new["end_hour"]:
            raise BadInput("开始时间要早于结束时间")
        change["replies.limits"] = new
    if not change:
        raise BadInput("没有要改的内容")
    col("channel_accounts").update_one({"account_id": account["account_id"]}, {"$set": change})
    audit("reply_settings_updated", actor=user, target=account["account_id"], detail={k.replace(".", "_"): v for k, v in change.items()})


def switch(account: dict[str, Any], on: bool, permit: str, operator: str, reason: str, user: dict[str, Any]) -> None:
    """打开要写平台许可的凭证和操作人。没有「默认允许」。"""
    aid, permit, operator = account["account_id"], permit.strip(), operator.strip()
    if on:
        if not PLATFORMS[account["platform"]].reply_api:
            raise PublishError("只有带官方回复接口的平台能打开自动发送")
        if not permit or not operator:
            raise PublishError("要写明平台许可的凭证和操作人，才能打开自动发送")
        if not account["enabled"]:
            raise PublishError("这个账号没有启用，请先启用")
        change = {"on": True, "since": now(), "permit": permit, "operator": operator, "by": user["username"], "at": now(), "stopped": None}
        col("channel_accounts").update_one({"account_id": aid}, {"$set": {"replies.auto": change}})
    else:
        col("channel_accounts").update_one({"account_id": aid}, {"$set": {
            "replies.auto.on": False, "replies.auto.stopped": {"reason": reason.strip() or "人关掉的", "by": user["username"], "at": now()}}})
    audit("auto_reply_on" if on else "auto_reply_off", actor=user, target=aid, detail={"permit": permit, "operator": operator} if on else {"reason": reason.strip()})


def on_duty(account: dict[str, Any], user: dict[str, Any]) -> datetime:
    """今天我值班：到今天自动回的结束时间为止。"""
    until = today_start(now()) + timedelta(hours=conf(account)["limits"]["end_hour"])
    if until <= now():
        raise PublishError("今天自动回的时间已经过了")
    col("channel_accounts").update_one({"account_id": account["account_id"]}, {"$set": {"replies.duty": {"by": user["username"], "until": until}}})
    audit("reply_on_duty", actor=user, target=account["account_id"])
    return until


def resume_post(post: dict[str, Any], user: dict[str, Any]) -> None:
    col("comment_posts").update_one({"post_id": post["post_id"]}, {"$set": {"stopped": None}})
    audit("post_auto_reply_resumed", actor=user, target=post["post_id"], detail={"reason": (post["stopped"] or {}).get("reason")})


# ---- 系统停 ----

def turn_off(account_id: str, reason: str) -> None:
    """系统关掉自动发送。本来就关着的不动，也不告警。"""
    if col("channel_accounts").update_one({"account_id": account_id, "replies.auto.on": True}, {"$set": {
            "replies.auto.on": False, "replies.auto.stopped": {"reason": reason, "by": SYSTEM, "at": now()}}}).modified_count:
        audit("auto_reply_stopped", target=account_id, detail={"reason": reason})
        kinds.tell(f"账号 {account_id} 的自动发送停了（{now().astimezone(BEIJING):%m-%d %H:%M}）", f"{reason}。看过以后由运营重新打开")


def check_stop(account_id: str, post_id: str) -> None:
    """投诉多了、负面多了，就停这个账号的自动发送。"""
    acc = col("channel_accounts").find_one({"account_id": account_id})
    if not acc or not conf(acc)["auto"]["on"]:
        return
    lim, since = conf(acc)["limits"], conf(acc)["auto"]["since"]
    after = {"account_id": account_id, "type": {"$ne": None}}
    n = col("comments").count_documents({**after, "post_id": post_id, "type": "complaint", "at": {"$gte": max(now() - timedelta(hours=1), _utc(since))}})
    if n >= lim["complaints"]:
        return turn_off(account_id, f"同一条内容一小时内有 {n} 条投诉")
    last = list(col("comments").find(after, {"type": 1}).sort("at", -1).limit(kinds.RECENT))
    bad = sum(c["type"] in kinds.NEGATIVE for c in last)
    if bad * 100 > lim["negative_percent"] * kinds.RECENT:
        turn_off(account_id, f"最近 {kinds.RECENT} 条评论里有 {bad} 条负面的")


# ---- 这一条现在能不能自动发 ----

def _by_same_person(c: dict[str, Any], hours: int, at: datetime) -> bool:
    return bool(c["author"]) and sent_since(c["account_id"], at - timedelta(hours=hours), True, author=c["author"], comment_id={"$ne": c["comment_id"]}) > 0


def answered_lately(c: dict[str, Any]) -> bool:
    acc = col("channel_accounts").find_one({"account_id": c["account_id"]}) or {}
    return _by_same_person(c, conf(acc)["limits"]["person_hours"], now())


def answer_used_up(c: dict[str, Any], lim: dict[str, int], at: datetime) -> bool:
    return sent_since(c["account_id"], today_start(at), True, post_id=c["post_id"], **{"reply.answer_id": c["reply"]["answer_id"]}) >= lim["same_answer"]


def block(c: dict[str, Any], acc: dict[str, Any], post: dict[str, Any]) -> str:
    """为什么不能自动发；可以时返回空串。两条之间的间隔不在这里，发的时候用原子更新占。"""
    s, at = conf(acc), now()
    lim, sw = s["limits"], s["auto"]
    if not acc["enabled"] or not sw["on"] or not PLATFORMS[acc["platform"]].reply_api:
        return "自动发送没有打开"
    if not c["auto_ok"] or not c["type"] or KINDS[c["type"]].level != AUTO or not c["reply"] or not c["reply"]["answer_id"] or c["source"] != "api":
        return "这一条要由人点"
    if not lim["start_hour"] <= at.astimezone(BEIJING).hour < lim["end_hour"]:
        return f"只在 {lim['start_hour']} 点到 {lim['end_hour']} 点自动发"
    if not s["duty"] or _utc(s["duty"]["until"]) <= at:
        return "现在没有人值班"
    if post.get("stopped"):
        return f"这条内容停了自动回：{post['stopped']['reason']}"
    if _utc(c["at"]) < max(_utc(sw["since"]), at - timedelta(days=lim["max_age_days"])):
        return "是打开以前的评论，或者太久了"
    if not c["author"]:
        return "看不出是谁写的，没法防止重复打扰"
    if _by_same_person(c, lim["person_hours"], at):
        return "刚自动回过这个人"
    half = 2 if at - _utc(sw["since"]) < timedelta(days=kinds.HALF_DAYS) else 1
    for since, key, name in ((at - timedelta(hours=1), "per_hour", "这一小时"), (today_start(at), "per_day", "今天")):
        if sent_since(acc["account_id"], since, True) >= max(1, lim[key] // half):
            return f"{name}自动发的条数到上限了"
    if answer_used_up(c, lim, at):
        return "这个答案今天在这条内容下用够次数了"
    return ""


def take_gap(acc: dict[str, Any]) -> bool:
    """占住两条之间的间隔。几个进程同时来，只有一个占得到，所以上面的条数也不会数错。"""
    at = now()
    return bool(col("channel_accounts").update_one(
        {"account_id": acc["account_id"], "enabled": True, "replies.auto.on": True,
         "$or": [{"replies.auto_last": None}, {"replies.auto_last": {"$lte": at - timedelta(seconds=conf(acc)["limits"]["gap_seconds"])}}]},
        {"$set": {"replies.auto_last": at}}).modified_count)
