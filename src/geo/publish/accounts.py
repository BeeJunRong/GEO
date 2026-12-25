"""渠道账号（docs/29 §3）：客户同意由我们代发的记录、启用停用、每天几篇和间隔。密钥不在这里，见 keys.py。

每天几篇和间隔用一次原子更新占用，几个进程同时发也不会超。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..db import col
from ..jobs.quota import BEIJING
from ..utils.soft_delete import audit, live
from .keys import KeysError, hide, keys_of
from .platforms import PLATFORMS
from .platforms.base import AccountTrouble, Again, Refused, Unclear, is_web

SYSTEM = "系统"


class PublishError(ValueError):
    """现在不能这么做，说明写给操作的人看。接口层统一转 409。"""


class BadInput(ValueError):
    """填的内容不对。接口层统一转 422。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(t: datetime) -> datetime:
    return t.replace(tzinfo=timezone.utc)  # 库里读出来的时间不带时区


def _today() -> date:
    return _now().astimezone(BEIJING).date()


def find(account_id: str) -> dict[str, Any] | None:
    return col("channel_accounts").find_one(live({"account_id": account_id}))


def _checked(platform: str, new: dict[str, Any]) -> dict[str, Any]:
    if "name" in new and not new["name"]:
        raise BadInput("显示名不能为空")
    p = PLATFORMS[platform]
    if "origin_url" in new and (new["origin_url"] or p.needs_origin):
        if p.secure and not (is_web(new["origin_url"]) and new["origin_url"].lower().startswith("https://")):
            raise BadInput("网站地址要以 https:// 开头，密钥不能明文传")
        if not is_web(new["origin_url"]):
            raise BadInput("原文网址要以 http:// 或 https:// 开头" + ("。百家号必填，一般填品牌官网" if p.needs_origin else ""))
    return new


def create(product_id: str, platform: str, settings: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    if platform not in PLATFORMS:
        raise BadInput("没有这个平台")
    doc = {"account_id": f"ca-{uuid.uuid4().hex[:8]}", "product_id": product_id, "platform": platform, **_checked(platform, settings),
           "enabled": False, "stopped": None, "consent": None, "auto": False, "auto_since": None,
           "day": None, "day_used": 0, "last_at": None, "created_at": _now(), "created_by": user["username"]}
    col("channel_accounts").insert_one(doc)
    audit("channel_account_added", actor=user, target=doc["account_id"], detail={"platform": platform, "name": doc["name"]})
    return doc


def _consent(c: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    if not c["agreed_by"].strip() or not c["note"].strip():
        raise BadInput("客户同意的记录要写全：谁同意的、哪天、说明")
    if c["agreed_on"] > _today():
        raise BadInput("客户同意的日期不能晚于今天")
    return {"agreed_by": c["agreed_by"].strip(), "agreed_on": c["agreed_on"].isoformat(), "note": c["note"].strip(),
            "recorded_by": user["username"], "recorded_at": _now()}


def update(account: dict[str, Any], new: dict[str, Any], user: dict[str, Any]) -> None:
    """改设置。new 里只有要改的几项。"""
    change = _checked(account["platform"], dict(new))
    if "consent" in change:
        change["consent"] = _consent(change["consent"], user)
    if change.get("auto") and PLATFORMS[account["platform"]].way != "direct":
        raise PublishError("只有系统直接发的平台能开「审核通过后自动发」，这个平台要由人来发")
    if change.get("auto") and not account["auto"]:
        change["auto_since"] = _now()  # 以前审完的不会一下子全发出去
    if not change:
        raise BadInput("没有要改的内容")
    col("channel_accounts").update_one({"account_id": account["account_id"]}, {"$set": change})
    audit("channel_account_updated", actor=user, target=account["account_id"], detail=change)


def check(account: dict[str, Any]) -> str:
    """发一个测试请求。只是试一下：不管结果如何都不改账号。"""
    platform = PLATFORMS[account["platform"]]
    if not platform.can_check:
        raise PublishError(f"{platform.label}没有测试连接的办法")
    mine: dict[str, str] = {}
    try:
        mine = keys_of(account)
        message = platform.check(account, mine)
    except KeysError as exc:
        raise PublishError(str(exc)) from None
    except (Refused, AccountTrouble, Unclear, Again) as exc:
        raise PublishError(hide(str(exc), mine)) from None
    except Exception as exc:  # noqa: BLE001  # 报错内容里可能有密钥，只记类型
        raise PublishError(f"测试的时候程序出错（{type(exc).__name__}）") from None
    return message


def set_enabled(account: dict[str, Any], on: bool, reason: str, user: dict[str, Any]) -> None:
    aid = account["account_id"]
    if on:
        if not account["consent"]:
            raise PublishError("还不能启用：先记下客户同意由我们代发，谁同意的、哪天、说明")
        try:
            if PLATFORMS[account["platform"]].key_fields:
                keys_of(account)
        except KeysError as exc:
            raise PublishError(f"还不能启用：{exc}") from None
        change = {"enabled": True, "stopped": None, "replies.auto.on": False}  # 自动回复要另外由人打开（docs/30 §7）
    else:
        if not reason.strip():
            raise PublishError("停用要写原因")
        change = {"enabled": False, "stopped": {"reason": reason.strip(), "by": user["username"], "at": _now()}}
    col("channel_accounts").update_one({"account_id": aid}, {"$set": change})
    audit("channel_account_enabled" if on else "channel_account_disabled", actor=user, target=aid, detail={"reason": reason.strip()})


def stop(account_id: str, reason: str) -> None:
    """平台说账号有问题，系统停掉它。要由人处理好再启用。"""
    col("channel_accounts").update_one({"account_id": account_id}, {"$set": {
        "enabled": False, "stopped": {"reason": reason, "by": SYSTEM, "at": _now()}}})
    audit("channel_account_stopped", target=account_id, detail={"reason": reason})


# ---- 每天几篇、间隔 ----

def used_today(account: dict[str, Any]) -> int:
    return account["day_used"] if account["day"] == str(_today()) else 0


def limit_reached(account: dict[str, Any]) -> str:
    """现在为什么要等；不用等时返回空串。只用来显示和少做无用功，真正占用靠 take。"""
    if (n := used_today(account)) >= account["per_day"]:
        return f"今天已经发了 {n} 篇，到了这个账号的上限，明天再发"
    if account["last_at"] and (at := _utc(account["last_at"]) + timedelta(minutes=account["gap_minutes"])) > _now():
        return f"离上一篇的间隔还不够，{at.astimezone(BEIJING):%m-%d %H:%M} 以后再发"
    return ""


def take(account: dict[str, Any]) -> bool:
    """占一篇。账号停用、今天满了或者间隔不够时返回 False。"""
    now, today = _now(), str(_today())
    free = {"account_id": account["account_id"], "enabled": True, "deleted_at": None,
            "$or": [{"last_at": None}, {"last_at": {"$lte": now - timedelta(minutes=account["gap_minutes"])}}]}
    same_day = {"$inc": {"day_used": 1}, "$set": {"last_at": now}}
    new_day = {"$set": {"day": today, "day_used": 1, "last_at": now}}
    return any(col("channel_accounts").update_one({**free, **q}, change).modified_count for q, change in (
        ({"day": today, "day_used": {"$lt": account["per_day"]}}, same_day), ({"day": {"$ne": today}}, new_day)))


def give_back(account_id: str) -> None:
    """平台明确没收，这篇不算。间隔照算。"""
    col("channel_accounts").update_one({"account_id": account_id, "day": str(_today()), "day_used": {"$gt": 0}}, {"$inc": {"day_used": -1}})


def count_by_hand(account_id: str) -> None:
    """人自己发的也算一篇。已经发了，所以不看上限。"""
    now, today = _now(), str(_today())
    if not col("channel_accounts").update_one({"account_id": account_id, "day": today},
                                              {"$inc": {"day_used": 1}, "$set": {"last_at": now}}).matched_count:
        col("channel_accounts").update_one({"account_id": account_id}, {"$set": {"day": today, "day_used": 1, "last_at": now}})
