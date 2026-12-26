"""执行进程发布的部分：自动建任务、领一条、发一条（docs/29 §5）。

「待发」改成「正在发」是一次原子更新，几个进程同时抢也只有一个能拿到。
只要请求可能已经到了平台，又不知道结果，就记「结果不明」，由人看过再定，这里绝不重发。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument

from ..alerts import send_alert
from ..content.review import ReviewError
from ..db import col
from ..jobs.store import LEASE
from ..utils.soft_delete import audit, live
from . import accounts, keys, links, records, tasks
from .platforms import PLATFORMS
from .platforms.base import AccountTrouble, Again, Refused, Unclear
from .tasks import recheck as _recheck


SYSTEM_OWNER = accounts.SYSTEM
RETRIES = 4       # 能重发的平台最多再发几次
FIRST_WAIT_S = 60  # 之后每次翻倍


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _claim(task: dict[str, Any], worker: str) -> dict[str, Any] | None:
    return col("publish_tasks").find_one_and_update(
        {"task_id": task["task_id"], "status": "waiting"},
        {"$set": {"status": "sending", "lease_owner": worker, "lease_until": _now() + LEASE, "updated_at": _now()}, "$inc": {"attempt": 1}},
        return_document=ReturnDocument.AFTER)


def _finish(task: dict[str, Any], status: str, reason: str = "", ref: str = "", more: dict[str, Any] | None = None) -> bool:
    """记结果，返回记没记上。租约过期后才收到回答的也要记，那是真的结果；人已经处理过的不再改。"""
    done = col("publish_tasks").update_one(
        {"task_id": task["task_id"], "attempt": task["attempt"], "status": {"$in": ["sending", "unknown"]}},
        {"$set": {"status": status, "reason": reason, "updated_at": _now(), **({"platform_ref": ref} if ref else {}), **(more or {})},
         "$unset": {"lease_owner": "", "lease_until": ""}}).modified_count
    if done and status != "waiting":
        audit("publish_sent", target=task["task_id"], detail={"status": status, "reason": reason, "attempt": task["attempt"]})
    return bool(done)


def _alert(task: dict[str, Any], what: str, detail: str) -> None:
    """消息要经过群聊平台，不写品牌、标题和平台的原话。"""
    send_alert("publish_failed", f"{PLATFORMS[task['platform']].label}{what}", f"{detail}。到「优化 › 发布」看原因")


def _unclear(task: dict[str, Any], reason: str) -> None:
    if _finish(task, "unknown", reason):  # 几个进程同时看到租约过期，只告警一次
        _alert(task, f"发布任务 {task['task_id']} 第 {task['attempt']} 次结果不明", "先到平台看有没有发出去，再到页面上选。系统不会重发")


def _expire(worker: str) -> None:
    """正在发的进程没了，或者自己上一条发到一半出了错：不知道发没发出去。"""
    for t in col("publish_tasks").find({"status": "sending", "$or": [{"lease_until": {"$lt": _now()}}, {"lease_owner": worker}]}):
        _unclear(t, "发的时候程序中断了")


def _again(task: dict[str, Any], why: str, maybe: bool) -> None:
    """隔一会儿再发。试够了还不行：可能收到过的记结果不明，肯定没收到的记失败。"""
    n, maybe = task.get("retries") or 0, maybe or bool(task.get("maybe_sent"))
    if n >= RETRIES and maybe:  # 可能已经发出去了，这一篇照算
        _unclear(task, f"试了 {n + 1} 次都没成：{why}")
        return
    accounts.give_back(task["account_id"])
    if n >= RETRIES:
        if _finish(task, "failed", f"试了 {n + 1} 次都没成：{why}"):
            _alert(task, f"发布任务 {task['task_id']} 没有发出去", "连不上网站")
        return
    at = _now()
    _finish(task, "waiting", why, more={"retries": n + 1, "retry_at": at + timedelta(seconds=FIRST_WAIT_S * 2 ** n), "updated_at": at,
                                        "maybe_sent": maybe})


def _done(task: dict[str, Any], acc: dict[str, Any], got: Any) -> None:
    """平台收下了。网站直接给了网址的，当场登记。"""
    more = {"links": task["links"], **({"published_url": got.url, "published_at": _now()} if got.status == "published" else {})}
    if _finish(task, got.status, ref=got.ref, more=more) and got.status == "published":
        records.register_task({**task, "platform_ref": got.ref}, acc, got.url, SYSTEM_OWNER)


def _plan_auto() -> None:
    """打开了自动发的账号：打开以后才审完、也选好标识的稿，建一条任务。"""
    for acc in col("channel_accounts").find(live({"enabled": True, "auto": True})):
        ready = {"product_id": acc["product_id"], "status": "approved", "publish_info": {"$ne": None}}
        for d in col("content_drafts").find(live(ready), {"before": 0}):
            rev, reviews = d.get("rev") or 1, d.get("reviews") or {}
            if len(reviews) < 2 or max(r["at"] for r in reviews.values()) < acc["auto_since"]:
                continue
            if not col("publish_tasks").find_one({"draft_id": d["draft_id"], "rev": rev, "account_id": acc["account_id"]}):
                try:
                    tasks.create(d, rev, acc, None)
                except (ReviewError, accounts.PublishError):
                    pass  # 还不能发，原因在页面上看得到


def _send(task: dict[str, Any], worker: str) -> bool:
    """发一条。返回 False 表示还要等，没有动它。"""
    acc = accounts.find(task["account_id"])
    if tasks.not_today(task) or tasks.holding(task, acc)[1] or not col("products").find_one(live({"product_id": task["product_id"]})):
        return False
    task = _claim(task, worker)
    if not task:
        return False
    if why := _recheck(task):
        _finish(task, "failed", f"发之前又查了一遍：{why}")
        _alert(task, f"发布任务 {task['task_id']} 没有发出去", "发之前的检查没有通过")
        return True
    task["links"] = links.still_good(task.get("links") or [])
    task["earlier"] = tasks.earlier(task)
    mine: dict[str, str] = {}
    try:
        mine = keys.keys_of(acc)
        if not accounts.take(acc):  # 刚被别的稿占了
            _finish(task, "waiting")
            return False
    except keys.KeysError:
        _finish(task, "waiting")
        return False
    platform = PLATFORMS[task["platform"]]
    try:
        got = platform.send(task["content"], task["info"], acc, mine, task)
    except (Refused, AccountTrouble) as exc:
        why = keys.hide(str(exc), mine)
        if isinstance(exc, AccountTrouble):  # 先停账号：记完结果再停，中间断了，别的稿会接着发
            accounts.stop(acc["account_id"], why)
        accounts.give_back(acc["account_id"])
        _finish(task, "failed", why)
        if isinstance(exc, AccountTrouble):
            _alert(task, f"账号 {acc['account_id']} 停用了", f"发布任务 {task['task_id']} 没有发出去，处理好以后由运营重新启用")
        else:
            _alert(task, f"发布任务 {task['task_id']} 第 {task['attempt']} 次没有发出去", "平台没有收下")
    except Again as exc:
        _again(task, keys.hide(str(exc), mine), exc.maybe)
    except Unclear as exc:
        _unclear(task, keys.hide(str(exc), mine))
    except Exception as exc:  # noqa: BLE001  # 报错内容里可能有密钥，只记类型
        _unclear(task, f"发的时候程序出错（{type(exc).__name__}）")
    else:
        _done(task, acc, got)
    return True


def publish_once(worker: str) -> bool:
    """最多发一条，返回有没有发。出了错只打印类型，不能连累采集和打分。"""
    try:
        _expire(worker)
        _plan_auto()
        by_system = [k for k, p in PLATFORMS.items() if p.way != "manual"]
        waiting = col("publish_tasks").find(live({"status": "waiting", "platform": {"$in": by_system}})).sort("created_at", 1)
        return any(_send(t, worker) for t in list(waiting))
    except Exception as exc:  # noqa: BLE001
        print(f"[publish] 出错，稍后再看: {type(exc).__name__}")
        return False
