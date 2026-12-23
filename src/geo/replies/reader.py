"""读公众号自己文章下的留言（docs/30 §2）。只读，不发任何内容。出错等下一次，账号有问题就停账号。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import col
from ..jobs.quota import BEIJING
from ..publish import accounts, keys
from ..publish.platforms import PLATFORMS
from ..publish.platforms.base import AccountTrouble, Refused, Unclear
from ..utils.soft_delete import live
from . import inbox, kinds, weixin
from .kinds import conf

ARTICLE_DAYS = 14  # 只读这么多天内发的文章
LOOK_BACK = 3      # 平台第二天才给得出文章，有时还会晚，所以多查几天
LOOK_EVERY = timedelta(hours=4)


def now() -> datetime:
    return datetime.now(timezone.utc)


def _find_posts(acc: dict[str, Any], token: str) -> None:
    """查最近几天自己发了哪些文章。第一次查满 14 天。"""
    last, today = acc["replies"].get("looked_at"), now().astimezone(BEIJING).date()
    if last and now() - accounts._utc(last) < LOOK_EVERY:
        return
    for ago in range(LOOK_BACK if last else ARTICLE_DAYS, 0, -1):
        day = (today - timedelta(days=ago)).isoformat()
        for a in weixin.articles(day, token):
            inbox.post_of(acc, a["title"], a["url"], a["ref"], day)
    col("channel_accounts").update_one({"account_id": acc["account_id"]}, {"$set": {"replies.looked_at": now()}})


def _read_post(acc: dict[str, Any], post: dict[str, Any], token: str) -> None:
    fresh = []
    for c in weixin.comments(post["ref"], token):
        if (c.get("reply") or {}).get("content"):
            inbox.seen_reply(acc, c["user_comment_id"], c["reply"]["content"])
        else:
            fresh.append(c)
    items = [{"text": c["content"], "ref": c["user_comment_id"], "author": c.get("openid"),
              "at": datetime.fromtimestamp(c.get("create_time") or now().timestamp(), timezone.utc)} for c in fresh if c["content"].strip()]
    inbox.add(acc, post, items, "api")


def _read(acc: dict[str, Any]) -> str:
    """返回这次读得怎么样，空串是正常。"""
    mine: dict[str, str] = {}
    try:
        mine = keys.keys_of(acc)
        token = weixin.get_token(mine)
        _find_posts(acc, token)
        since = (now().astimezone(BEIJING).date() - timedelta(days=ARTICLE_DAYS)).isoformat()
        for post in col("comment_posts").find({"account_id": acc["account_id"], "ref": {"$ne": None}, "day": {"$gte": since}}):
            try:
                _read_post(acc, post, token)
            except Refused:  # 这一篇读不了，不耽误别的
                continue
    except keys.KeysError as exc:
        return str(exc)
    except AccountTrouble as exc:
        stop_account(acc["account_id"], keys.hide(str(exc), mine))
        return keys.hide(str(exc), mine)
    except (Refused, Unclear, weixin.AlreadyReplied) as exc:
        return f"这次没有读成：{keys.hide(str(exc), mine)}"
    return ""


def stop_account(account_id: str, reason: str) -> None:
    """平台说账号有问题：整个账号停用，自动发送也关掉，都要由人恢复。"""
    accounts.stop(account_id, reason)
    col("channel_accounts").update_one({"account_id": account_id, "replies.auto.on": True}, {"$set": {
        "replies.auto.on": False, "replies.auto.stopped": {"reason": reason, "by": accounts.SYSTEM, "at": now()}}})
    kinds.tell(f"账号 {account_id} 停用了", "留言接口说限流、没有权限或者账号异常。处理好以后由运营重新启用")


def read_due() -> bool:
    """到时间了的账号读一次。先占住下一次的时间，几个进程不会同时读一个账号。"""
    did = False
    due = live({"enabled": True, "replies.read": True, "platform": {"$in": [k for k, p in PLATFORMS.items() if p.reply_api]},
                "$or": [{"replies.next_read": None}, {"replies.next_read": {"$lte": now()}}]})
    for acc in list(col("channel_accounts").find(due)):
        if not col("products").find_one(live({"product_id": acc["product_id"]})):
            continue
        later = now() + timedelta(minutes=conf(acc)["limits"]["read_minutes"])
        if not col("channel_accounts").update_one({**due, "account_id": acc["account_id"]}, {"$set": {"replies.next_read": later}}).modified_count:
            continue
        note = _read(acc)
        col("channel_accounts").update_one({"account_id": acc["account_id"]}, {"$set": {"replies.read_at": now(), "replies.read_note": note}})
        did = True
    return did
