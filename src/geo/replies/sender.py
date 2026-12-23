"""把一条回复发到公众号（docs/30 §6）。人点的和自动发的走同一段代码，一次一条。

「写好了」改成「正在发」是一次原子更新，两个人同时点也只发一次。不知道结果的记「结果不明」，绝不重发。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument

from ..db import col
from ..publish import keys
from ..publish.accounts import PublishError
from ..publish.platforms import PLATFORMS
from ..publish.platforms.base import AccountTrouble, Refused, Unclear
from ..utils.soft_delete import audit, live
from . import auto, inbox, kinds, reader, weixin

STUCK = timedelta(minutes=2)  # 两次请求各最多 30 秒，超过这么久说明程序没了
BY_SYSTEM = "自动"


def now() -> datetime:
    return datetime.now(timezone.utc)


def _finish(c: dict[str, Any], status: str, reason: str = "", says: str = "") -> bool:
    """记结果。已经改成「结果不明」以后才收到回答的也要记；人处理过的不再改。"""
    done = col("comments").update_one({"_id": c["_id"], "sent_at": c["sent_at"], "status": {"$in": ["sending", "unknown"]}},
                                      {"$set": {"status": status, "reason": reason, "platform_says": says or reason, "updated_at": now()}}).modified_count
    if done:
        audit("comment_reply_sent", target=c["comment_id"], detail={"status": status, "by": c["sent_by"], "reason": reason, "answer_id": c["reply"]["answer_id"],
                                                                    "answer_rev": c["reply"]["answer_rev"]})
    return bool(done)


def _unclear(c: dict[str, Any], reason: str) -> None:
    if _finish(c, "unknown", reason):
        kinds.tell(f"评论 {c['comment_id']} 的回复结果不明", "先到公众平台看有没有回上，再到页面上选。系统不会重发")


def expire() -> None:
    """发到一半程序没了的，不知道发没发出去。"""
    for c in col("comments").find({"status": "sending", "sent_at": {"$lt": now() - STUCK}}):
        _unclear(c, "发的时候程序中断了")


def send(c: dict[str, Any], acc: dict[str, Any], who: str, by_auto: bool = False) -> str:
    """发一条，返回发完的状态。发之前的检查由调用的地方做。"""
    if not PLATFORMS[acc["platform"]].reply_api or c["source"] != "api":
        raise PublishError("这一条要复制到平台上回，回完点「已回」")
    mine: dict[str, str] = {}
    try:
        mine = keys.keys_of(acc)
    except keys.KeysError as exc:
        raise PublishError(str(exc)) from None
    before = ["ready"] if by_auto else ["ready", "failed"]
    at = now()
    at = at.replace(microsecond=at.microsecond // 1000 * 1000)  # 数据库只存到毫秒，后面要拿它对是不是这一次
    c = col("comments").find_one_and_update({"_id": c["_id"], "status": {"$in": before}, "reply.no": c["reply"]["no"], "reply.text": c["reply"]["text"]},
                                            {"$set": {"status": "sending", "sent_by": who, "sent_at": at, "auto": by_auto, "updated_at": at}},
                                            return_document=ReturnDocument.AFTER)
    if not c:
        raise PublishError("状态刚刚变了，请刷新后再看")
    post, asked = col("comment_posts").find_one({"post_id": c["post_id"]}), False
    try:
        token = weixin.get_token(mine)
        asked = True
        says = weixin.reply(post["ref"], c["platform_ref"], c["reply"]["text"], token)
    except weixin.AlreadyReplied:
        _finish(c, "closed", "平台说这条已经回复过，这次没有发出去")
    except AccountTrouble as exc:
        why = keys.hide(str(exc), mine)
        reader.stop_account(acc["account_id"], why)  # 先停账号再记结果，中间断了也不会接着发
        _finish(c, "failed", why)
    except Refused as exc:
        _finish(c, "failed", keys.hide(str(exc), mine))
    except Unclear as exc:
        why = keys.hide(str(exc), mine)
        if asked:
            _unclear(c, why)
        else:
            _finish(c, "failed", f"取凭据没有成功，回复没有发出去：{why}")
    except Exception as exc:  # noqa: BLE001  # 报错内容里可能有密钥，只记类型
        _unclear(c, f"发的时候程序出错（{type(exc).__name__}）")
    else:
        _finish(c, "replied", says=says)
    return col("comments").find_one({"_id": c["_id"]})["status"]


def send_by_person(c: dict[str, Any], acc: dict[str, Any] | None, no: int, user: dict[str, Any]) -> str:
    inbox.check_ready(c, acc, no)
    audit("comment_reply_clicked", actor=user, target=c["comment_id"], detail={"no": no})
    return send(c, acc, user["username"])


def _send_auto(acc: dict[str, Any]) -> bool:
    """这个账号最多自动发一条。"""
    auto_ones = live({"account_id": acc["account_id"], "status": "ready", "auto_ok": True})
    for c in list(col("comments").find(auto_ones).sort("at", 1)):
        post = col("comment_posts").find_one({"post_id": c["post_id"]})
        if auto.block(c, acc, post):
            _tell_used_up(c, acc)
            continue
        if why := inbox.recheck(c):
            inbox._move(c, ("ready",), {"status": "human", "reason": f"发之前又查了一遍：{why}"})
            continue
        if not auto.take_gap(acc):
            return False
        acc = col("channel_accounts").find_one({"account_id": acc["account_id"]})
        if auto.block(c, acc, col("comment_posts").find_one({"post_id": c["post_id"]})):  # 占到间隔以后再看一眼，别的进程可能刚发过
            return False
        send(c, acc, BY_SYSTEM, by_auto=True)
        return True
    return False


def _tell_used_up(c: dict[str, Any], acc: dict[str, Any]) -> None:
    """同一个答案用够次数了：问的人多，说明正文里该写。一天只提醒一次。"""
    if not c["reply"]["answer_id"] or not auto.answer_used_up(c, kinds.conf(acc)["limits"], now()):
        return
    day = auto.today_start(now()).date().isoformat()
    mark = f"told.{c['reply']['answer_id']}"
    if col("comment_posts").update_one({"post_id": c["post_id"], mark: {"$ne": day}}, {"$set": {mark: day}}).modified_count:
        kinds.tell(f"标准答案 {c['reply']['answer_id']} 今天用够次数了", "同一条内容下很多人问同一件事，建议写进正文或者置顶")


def send_auto() -> bool:
    on = list(col("channel_accounts").find(live({"enabled": True, "replies.auto.on": True})))
    return any([_send_auto(a) for a in on if col("products").find_one(live({"product_id": a["product_id"]}))])
