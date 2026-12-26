"""撤下发过的文章（docs/29 §17）。自己的官网由系统去撤，别的平台由人删掉以后回来登记。

发布任务和投放登记都留着：登记也是要留三年的广告档案，只记上撤下的时间，不再算作还在网上的文章。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.soft_delete import audit
from . import accounts, keys
from .accounts import BadInput, PublishError
from .platforms import PLATFORMS
from .platforms.base import AccountTrouble, Again, Refused, Unclear


def block(task: dict[str, Any]) -> str:
    """现在为什么不能撤；可以撤时返回空串。"""
    if task.get("replaced_by"):
        return f"这一篇已经更新成第 {task['replaced_by']} 版，到那一条里撤"
    return "" if task["status"] == "published" else "只有已经发布的才能撤下"


def _ask_site(task: dict[str, Any]) -> None:
    account = accounts.find(task["account_id"])
    if not account:
        raise PublishError("账号没有了，请自己到网站上删掉，再选「已经自己删掉了」")
    mine: dict[str, str] = {}
    try:
        mine = keys.keys_of(account)
        PLATFORMS[task["platform"]].withdraw(account, mine, task)
    except keys.KeysError:
        raise PublishError("密钥没填，或者密钥文件读不了，请管理员在服务器上处理") from None
    except (Refused, AccountTrouble, Again, Unclear) as exc:
        raise PublishError(f"没有撤下：{keys.hide(str(exc), mine)}。可以再试一次，或者自己到网站上删掉，再选「已经自己删掉了」") from None


def withdraw(task: dict[str, Any], reason: str, by_hand: bool, user: dict[str, Any]) -> None:
    """by_hand：人已经自己删掉了，只登记。"""
    if why := block(task):
        raise PublishError(why)
    if not reason.strip():
        raise BadInput("写一下为什么撤下")
    if not by_hand:
        if not PLATFORMS[task["platform"]].updates:
            raise PublishError("这个平台不能从这里撤下。先到平台删掉，再选「已经自己删掉了」")
        _ask_site(task)
    now = datetime.now(timezone.utc)
    if not col("publish_tasks").update_one({"task_id": task["task_id"], "status": "published", "replaced_by": None},
                                           {"$set": {"status": "withdrawn", "reason": f"撤下的原因：{reason.strip()}", "updated_at": now}}).matched_count:
        raise PublishError("状态刚刚变了，请刷新后再看")
    col("publish_records").update_many({"draft_id": task["draft_id"], "account_id": task["account_id"], "published_url": task.get("published_url")},
                                       {"$set": {"withdrawn_at": now, "withdrawn_by": user["username"]}})
    audit("publish_withdrawn", actor=user, target=task["task_id"], detail={"reason": reason.strip(), "by_hand": by_hand, "url": task.get("published_url")})
