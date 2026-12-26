"""投放登记：真的发布了的才有（docs/29 §10）。也是要留三年的广告档案，所以把原文、审核记录和标识一起存下来。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..content.review import FIELDS, ReviewError, check_publishable
from ..db import col
from ..report.sources import site
from ..utils.soft_delete import live
from .accounts import is_web
from .platforms import PLATFORMS

DRYRUN = "dryrun"  # 官网部署的占位结果，以前写进来过


def registered(query: dict[str, Any]) -> dict[str, Any]:
    """查登记都用它：去掉已删的和占位的。"""
    return live({**query, "channel": {"$ne": DRYRUN}})


def standing(query: dict[str, Any]) -> dict[str, Any]:
    """还在网上的：登记过、没有撤下。"""
    return registered({**query, "withdrawn_at": None})


def content_of(draft: dict[str, Any]) -> dict[str, Any]:
    """要发出去的内容。有配图的带着配图，专题还带着一组文章。"""
    return {**{k: draft.get(k) or ([] if k == "body_paragraphs" else "") for k in FIELDS}, **({"items": draft["items"]} if draft.get("kind") == "hub" else {}),
            **({"images": draft["images"]} if draft.get("images") else {})}


def info_of(draft: dict[str, Any]) -> dict[str, Any] | None:
    """这一版选好的广告和 AI 标识。稿子改过，以前选的就不算。"""
    info = draft.get("publish_info")
    return info if info and info["rev"] == (draft.get("rev") or 1) else None


def check_info(draft: dict[str, Any]) -> None:
    if not info_of(draft):
        raise ReviewError("还不能投放：先选要不要标「广告」、AI 内容怎么标识")


def check_url(url: str) -> str:
    if not is_web(url.strip()):
        raise ReviewError("网址要填读者能打开的，以 http:// 或 https:// 开头")
    return url.strip()


def register_publish(draft_id: str, channel: str, published_url: str, owner: str) -> dict[str, Any]:
    """登记自己网站上发的。发到客户账号的由 register_task 写。"""
    draft = col("content_drafts").find_one(live({"draft_id": draft_id}))
    if not draft:
        raise ValueError(f"草稿不存在或已删除：{draft_id}")
    check_publishable(draft)
    check_info(draft)
    rec = {
        "record_id": f"pub-{uuid.uuid4().hex[:8]}",
        "draft_id": draft_id,
        "rev": draft.get("rev") or 1,  # 发出去的是第几版
        "product_id": draft.get("product_id"),  # B4 隔离：随草稿继承
        "question_id": draft.get("question_id"),
        "platform": None,
        "channel": channel,
        "site": site(check_url(published_url)),
        "published_url": check_url(published_url),
        "published_at": datetime.now(timezone.utc),
        "owner": owner,
        "info": info_of(draft), "content": content_of(draft), "reviews": draft["reviews"],
    }
    col("publish_records").insert_one(rec)
    rec.pop("_id", None)
    return rec


def register_task(task: dict[str, Any], account: dict[str, Any], url: str, owner: str) -> None:
    """发布任务标成已发布时登记。同一个任务只有一条，改网址就改这一条。

    网站上同一页只有一条，更新以后内容换成最新的，以前每一版的原文在发布任务里。专题一个账号只有一页；
    文章看网址：和以前那一版的网址一样，就是更新了同一页。
    """
    same = {"draft_id": task["draft_id"], "account_id": task["account_id"]}
    old = col("publish_records").find_one(live({**same, "published_url": url, "task_id": {"$ne": task["task_id"]}}))
    renew = bool(old) or "items" in task["content"]
    sent = {**{k: task[k] for k in ("task_id", "rev", "info", "content", "reviews")}, "links": task.get("links") or []}
    record_id = old["record_id"] if old else f"pub-{task['draft_id']}-{task['account_id']}" if renew else f"pub-{task['task_id']}"
    col("publish_records").update_one({"record_id": record_id}, {
        "$unset": {"facts_seen": ""},  # 换了新的一版，以前看过的不算了
        "$set": {"published_url": url, "site": site(url), "owner": owner, "deleted_at": None, "withdrawn_at": None, **(sent if renew else {}),
                 **({"renewed_at": datetime.now(timezone.utc)} if old else {})},
        "$setOnInsert": {**({} if renew else sent), **{k: task[k] for k in ("draft_id", "product_id", "question_id", "platform", "account_id")},
                         "channel": PLATFORMS[task["platform"]].label, "account": account["name"], "consent": account["consent"],
                         "published_at": datetime.now(timezone.utc)}}, upsert=True)
    col("publish_tasks").update_many({**same, "task_id": {"$ne": task["task_id"]}, "rev": {"$lt": task["rev"]}, "$or": [
        {"published_url": url}, *([{"platform_ref": task["platform_ref"]}] if task.get("platform_ref") else [])]}, {"$set": {"replaced_by": task["rev"]}})
