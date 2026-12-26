"""发布任务（docs/29 §5）。同一版稿对同一个账号只有一条，靠数据库的唯一索引。

发的是建任务时存下的那一版原文，稿子以后再改也不会变。真正去发在 sender.py。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..content import hubs, pictures
from ..content.review import check_publishable, publish_block, version_of
from ..db import col
from ..scoring.claims import BEIJING
from ..utils.product_match import BASELINE_PRODUCT_ID
from ..utils.soft_delete import audit, live
from . import accounts, keys, links, records, withdraw
from .accounts import SYSTEM, BadInput, PublishError, is_web
from .platforms import PLATFORMS
from .platforms.base import paragraphs, placed, table_rows

STATUS = {"waiting": "待发", "sending": "正在发", "draft_box": "已写进草稿箱", "in_review": "平台审核中", "published": "已发布",
          "failed": "失败", "unknown": "结果不明", "cancelled": "不发了", "withdrawn": "已撤下"}
AI_LABELS = {"text": "正文最后写明", "platform": "用平台的声明功能", "both": "两样都做"}
EDITOR, OPERATOR = "编辑", "运营"

# 人看过以后能选什么：结果 -> (哪些状态下能选, 选了变成什么)
CHOICES: dict[str, tuple[tuple[str, ...], str]] = {
    "published": (("waiting", "draft_box", "in_review", "failed", "unknown", "published"), "published"),
    "not_sent": (("failed", "unknown"), "waiting"),
    "rejected": (("draft_box", "in_review"), "failed"),
    "cancelled": (("waiting", "failed"), "cancelled"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_indexes() -> None:
    col("publish_tasks").create_index([("draft_id", 1), ("rev", 1), ("account_id", 1)], unique=True)
    col("publish_tasks").create_index("status")


# ---- 发之前要选的 ----

def _names(items: list[str], what: str, most: int) -> list[str]:
    names = list(dict.fromkeys(x.strip() for x in items if x.strip()))
    if len(names) > most or any(len(x) > 30 for x in names):
        raise BadInput(f"{what}最多 {most} 个，每个 30 字以内")
    return names


def save_info(draft: dict[str, Any], rev: int, info: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    """记下广告和 AI 标识的选择。还没发出去的任务跟着改。"""
    if info["ai_used"] and not info["ai_label"]:
        raise PublishError("用了 AI 就要选怎么标识")
    if not info["ai_used"] and draft.get("prompt_version"):
        raise PublishError("这篇是系统写的，要如实选「用了 AI」")
    if info["cover_url"] and not is_web(info["cover_url"]):
        raise BadInput("封面图网址要以 http:// 或 https:// 开头")
    info = {**info, "categories": _names(info["categories"], "分类", 5), "tags": _names(info["tags"], "标签", 10)}
    info = {**info, "ai_label": info["ai_label"] if info["ai_used"] else None, "rev": rev, "by": user["username"], "at": _now()}
    if not col("content_drafts").update_one({**version_of(draft["draft_id"], rev), "status": "approved"}, {"$set": {"publish_info": info}}).matched_count:
        raise PublishError("内容刚被改过或者还没写成，请刷新后重新看一遍再选")
    col("publish_tasks").update_many({"draft_id": draft["draft_id"], "rev": rev, "status": {"$in": ["waiting", "failed"]}}, {"$set": {"info": info}})
    audit("publish_info_saved", actor=user, target=draft["draft_id"], detail={k: info[k] for k in ("rev", "is_ad", "ai_used", "ai_label", "cover_url", "categories", "tags")})
    return info


# ---- 建任务 ----

def not_for(draft: dict[str, Any], platform: str) -> str:
    """审核过了、也选好标识的稿，为什么还不能发到这个平台；可以发时返回空串。"""
    if draft.get("kind") == "patch":
        return "这是改自己的页面的稿，改完网页后在「自己网站上发的」里登记"
    if draft.get("kind") == hubs.HUB and not PLATFORMS[platform].takes_links:
        return "专题只能发到自己的官网"
    return PLATFORMS[platform].problem(records.content_of(draft), records.info_of(draft))


def create(draft: dict[str, Any], rev: int, account: dict[str, Any], user: dict[str, Any] | None, not_before: date | None = None,
           link_ids: list[str] | None = None) -> dict[str, Any]:
    """一版稿发到一个账号。user 为空表示自动发，取消过的不会再捡起来。not_before：这一天起才发，空的是马上可以发。"""
    if account["product_id"] != (draft.get("product_id") or BASELINE_PRODUCT_ID):
        raise PublishError("这个账号不是这个品牌的")
    if (draft.get("rev") or 1) != rev:
        raise PublishError("内容刚被改过，请刷新后重新看一遍")
    check_publishable(draft)
    records.check_info(draft)
    if why := not_for(draft, account["platform"]):
        raise PublishError(why)
    if not account["enabled"]:
        raise PublishError("这个账号没有启用，请运营先启用")
    if link_ids and not PLATFORMS[account["platform"]].takes_links:
        raise PublishError("相关阅读只能附在自己官网的文章后面")
    chosen = links.chosen(account["product_id"], link_ids or [], draft["draft_id"])
    ensure_indexes()
    who = user["username"] if user else "自动"
    key = {"draft_id": draft["draft_id"], "rev": rev, "account_id": account["account_id"]}
    fresh = {"info": records.info_of(draft), "content": records.content_of(draft), "reviews": draft["reviews"], "links": chosen,
             "status": "waiting", "reason": "", "not_before": not_before.isoformat() if not_before else None, "created_by": who, "created_at": _now(), "updated_at": _now(),
             "retries": 0, "retry_at": None, "maybe_sent": False}
    try:
        col("publish_tasks").insert_one({
            **key, **fresh, "task_id": f"pt-{uuid.uuid4().hex[:10]}", "product_id": account["product_id"], "platform": account["platform"],
            "question_id": draft.get("question_id"), "question_text": draft.get("question_text"), "attempt": 0})
    except DuplicateKeyError:
        # 撤下的重新发要换编号：编号也是幂等键，不换的话网站会当成收过了
        again = {"$set": {**fresh, "task_id": f"pt-{uuid.uuid4().hex[:10]}", "attempt": 0}, "$unset": {"platform_ref": "", "published_url": "", "published_at": ""}}
        if not user or not (col("publish_tasks").update_one({**key, "status": "cancelled"}, {"$set": fresh}).modified_count
                            or col("publish_tasks").update_one({**key, "status": "withdrawn"}, again).modified_count):
            raise PublishError("这一版在这个账号上已经有一条发布任务了，在下面的列表里") from None
    task = col("publish_tasks").find_one(key)
    audit("publish_task_created", actor=user, target=task["task_id"], detail={**key, "platform": account["platform"], "auto": not user})
    return task


def earlier(task: dict[str, Any]) -> list[dict[str, Any]]:
    """这篇在同一个账号上以前发过、没有撤下的几版，新的在前。改过再发时，靠它找到网站上原来那一篇。"""
    if not PLATFORMS[task["platform"]].updates or "items" in task["content"]:
        return []
    return list(col("publish_tasks").find(live({"draft_id": task["draft_id"], "account_id": task["account_id"], "rev": {"$lt": task["rev"]},
                                                "status": {"$in": ["draft_box", "in_review", "published", "unknown"]}})).sort("rev", -1))


def _still_up(task: dict[str, Any]) -> str:
    """不能自动更新的平台：以前那一版还挂在网上时，返回它的网址。"""
    old = col("publish_records").find_one(records.standing({"draft_id": task["draft_id"], "account_id": task["account_id"], "rev": {"$lt": task["rev"]}}),
                                          sort=[("published_at", -1)])
    return "" if PLATFORMS[task["platform"]].updates or not old else old["published_url"]


def not_today(task: dict[str, Any]) -> str:
    """排在以后的日子发，返回是哪天；今天就能发返回空串。日子按北京时间算。"""
    day = task.get("not_before") or ""
    return day if day > datetime.now(BEIJING).date().isoformat() else ""


def reschedule(task: dict[str, Any], not_before: date | None, user: dict[str, Any]) -> None:
    day = not_before.isoformat() if not_before else None
    if not col("publish_tasks").update_one({"task_id": task["task_id"], "status": "waiting"}, {"$set": {"not_before": day, "updated_at": _now()}}).matched_count:
        raise PublishError("只有还没发的才能改日子")
    audit("publish_rescheduled", actor=user, target=task["task_id"], detail={"from": task.get("not_before"), "to": day})


# ---- 发之前再查 ----

def recheck(task: dict[str, Any]) -> str:
    """发之前再查一遍审核和事实。可以发时返回空串。"""
    draft = col("content_drafts").find_one(version_of(task["draft_id"], task["rev"]))
    if not draft:
        return "稿子改过或者删掉了，这一版不能再发"
    if records.content_of(draft) != task["content"]:
        return "稿子的文字和审核时不一样，这一版不能再发"
    if lost := hubs.gone(task["content"].get("items") or []):
        return f"专题里有文章撤下了，或者登记删掉了：{'、'.join(lost[:5])}。到「优化 › 专题」去掉它，再重新审核"
    if lost := pictures.gone(task["content"].get("images") or []):
        return f"有配图从图片库删掉了：{'、'.join(lost)}。到「优化 › 稿件」换掉它，再重新审核"
    return publish_block(draft) or PLATFORMS[task["platform"]].problem(task["content"], task["info"])


def waiting_until(task: dict[str, Any]) -> datetime | None:
    """自动重发排在什么时候；不用等返回 None。"""
    at = task.get("retry_at")
    if not at:
        return None
    at = at.replace(tzinfo=at.tzinfo or timezone.utc)
    return at if at > _now() else None


def holding(task: dict[str, Any], account: dict[str, Any] | None) -> tuple[str, str]:
    """待发的还在等什么：(该谁做, 原因)。不用等时都是空串。"""
    p = PLATFORMS[task["platform"]]
    if not account:
        return OPERATOR, "账号没有了"
    if not account["enabled"]:
        return OPERATOR, f"账号停用了：{account['stopped']['reason'] if account['stopped'] else '还没有启用'}。处理好以后重新启用"
    if p.key_fields and not keys.filled(account):
        return OPERATOR, "密钥没填，或者密钥文件读不了，请管理员在服务器上处理"
    if why := p.missing(task["info"]):
        return EDITOR, why
    if at := waiting_until(task):
        return SYSTEM, f"上次没发成，{at.astimezone(BEIJING):%m-%d %H:%M} 再试，已经试了 {task['retries']} 次"
    if why := accounts.limit_reached(account):
        return EDITOR if p.way == "manual" else SYSTEM, why
    return "", ""


# ---- 备稿 ----

def package(task: dict[str, Any], account: dict[str, Any] | None) -> dict[str, Any]:
    """给人复制的标题和正文，和发之前要做的事。不能发的时候不给。"""
    p, info, content = PLATFORMS[task["platform"]], task["info"], task["content"]
    if p.way != "manual" or task["status"] != "waiting":
        raise PublishError("只有自己复制去发、还没发的才能在这里复制")
    if why := holding(task, account)[1] or recheck(task):
        raise PublishError(f"现在不能发：{why}")
    parts = paragraphs(content, info)
    body = "\n\n".join(parts)
    warnings = [f"{name} {len(text)} 字，超过了{p.label}的 {top} 字，到「优化 › 稿件」改短，再重新审核" for name, text, top in
                (("标题", content["title"], p.title_max), ("正文", body, p.body_max)) if top and len(text) > top]
    todo = ["登录客户的账号。由账号的持有人登录，系统不保存密码", "把标题和正文贴过去，不要改字。要改就到「优化 › 稿件」改，再重新审核",
            f"上传封面图：{info['cover_url']}" if info["cover_url"] else "选一张封面图"]
    images = placed(content, info)
    todo += [f"在第 {x['after']} 段后面插入配图：{x['note']}" for x in images]
    if tables := [str(i) for i, x in enumerate(parts, 1) if table_rows(x)]:
        todo.append(f"第 {'、'.join(tables)} 段是表格。贴过去如果还是一串竖线，就用平台编辑器的表格功能照着画，字不要改")
    if info["ai_used"]:
        done = "正文最后已经写了 AI 说明。" if info["ai_label"] != "platform" else ""
        todo.append(f"{done}在发文页面找到创作声明一类的选项，选用了 AI")
    if info["is_ad"]:
        todo.append("正文第一行已经写了「广告」。发文页面有广告或商业推广的选项，也要选上")
    if old := _still_up(task):
        todo.insert(1, f"以前的一版还在网上：{old}。平台能改就改那一篇，不要再发一篇；改不了的先删掉它，再发新的")
    todo.append("发出去以后，复制读者能打开的网址，回来点「已发出，填网址」")
    return {"title": content["title"], "summary": content["summary"], "body": body, "paragraphs": parts, "images": images, "title_len": len(content["title"]), "body_len": len(body),
            "title_max": p.title_max, "body_max": p.body_max, "limit_note": p.limit_note, "todo": todo, "warnings": warnings}


# ---- 人填结果 ----

def set_result(task: dict[str, Any], result: str, url: str, note: str, user: dict[str, Any]) -> None:
    """人到平台看过以后填。状态在这期间变了就不改。"""
    if task.get("replaced_by"):
        raise PublishError(f"这一篇已经更新成第 {task['replaced_by']} 版，到那一条里改")
    allowed, status = CHOICES[result]
    if task["status"] not in allowed:
        raise PublishError(f"现在是「{STATUS[task['status']]}」，不能这么选")
    change: dict[str, Any] = {"status": status, "reason": "", "updated_at": _now()}
    if result == "published":
        url = records.check_url(url)
        change |= {"published_url": url, "published_at": task.get("published_at") or _now()}
    if result == "rejected":
        if not note.strip():
            raise PublishError("写一下平台说的原因")
        change["reason"] = f"平台没有通过：{note.strip()}"
    if result == "not_sent":
        if why := recheck(task):
            raise PublishError(f"不能重新发：{why}")
        change |= {"retries": 0, "retry_at": None, "maybe_sent": False}
    saved = col("publish_tasks").find_one_and_update({"task_id": task["task_id"], "status": task["status"], "attempt": task["attempt"]},
                                                     {"$set": change}, return_document=ReturnDocument.AFTER)
    if not saved:
        raise PublishError("状态刚刚变了，请刷新后再看")
    if result == "published":
        if task["status"] in ("waiting", "failed"):  # 别的状态在系统发的时候已经算过
            accounts.count_by_hand(task["account_id"])
        records.register_task(saved, col("channel_accounts").find_one({"account_id": task["account_id"]}), url, user["username"])
    audit("publish_result", actor=user, target=task["task_id"],
          detail={"result": result, "before": task["status"], "note": note.strip(), **({"url": url} if result == "published" else {})})


# ---- 页面 ----

def _next(task: dict[str, Any], account: dict[str, Any] | None) -> dict[str, str]:
    """下一步该谁做、做什么。"""
    p, status = PLATFORMS[task["platform"]], task["status"]
    if task.get("replaced_by"):
        return {"who": "", "what": ""}
    if status == "waiting":
        who, what = holding(task, account)
        if not what:
            by = EDITOR if p.way == "manual" else SYSTEM
            who, what = (by, f"排在 {day} 发") if (day := not_today(task)) else (EDITOR, "复制标题和正文，到平台发出去，再回来填网址") if p.way == "manual" else (SYSTEM, "排队中，轮到就发")
    else:
        who, what = {
            "sending": (SYSTEM, "正在发，等结果"),
            "draft_box": (EDITOR, p.draft_todo),
            "in_review": (EDITOR, "到平台后台看审核结果。通过了填网址，没通过点「平台没通过」"),
            "failed": (EDITOR, "按原因处理好，再点「重新发」；账号停用了的，先由运营启用"),
            "unknown": (EDITOR, "先到平台后台看一眼有没有发出去，再选。系统不会自己重发"),
        }.get(status, ("", ""))
    if status in ("draft_box", "in_review") and task["content"].get("images") and not p.pictures:
        what = f"这个平台的接口不收配图，配图没有带过去，要的话到后台自己插。{what}"
    return {"who": who, "what": what}


_SHOWN = ("task_id", "draft_id", "rev", "account_id", "platform", "question_text", "status", "reason", "not_before", "published_url", "published_at",
          "created_at", "created_by", "updated_at", "replaced_by")


def board(product_id: Any) -> dict[str, Any]:
    """「优化 › 发布」要的数据：账号、能发的稿、每一条发到哪了。"""
    accs = list(col("channel_accounts").find(live({"product_id": product_id}), {"_id": 0}).sort("created_at", 1))
    by_id = {a["account_id"]: a for a in accs}
    shown = [{**{k: t.get(k) for k in _SHOWN}, "title": t["content"]["title"], "platform_label": PLATFORMS[t["platform"]].label,
              "way": PLATFORMS[t["platform"]].way, "account": (by_id.get(t["account_id"]) or {}).get("name"), "status_label": f"已更新成第 {t['replaced_by']} 版" if t.get("replaced_by") else STATUS[t["status"]],
              "can_withdraw": withdraw.block(t) == "",
              "next": _next(t, by_id.get(t["account_id"])), "choices": [k for k, (allowed, _) in CHOICES.items() if t["status"] in allowed and not t.get("replaced_by")]}
             for t in col("publish_tasks").find(live({"product_id": product_id})).sort("created_at", -1)]
    drafts = []
    for d in col("content_drafts").find(live({"product_id": product_id, "status": "approved"}), {"before": 0}).sort("created_at", -1):
        block, info = publish_block(d), records.info_of(d)
        drafts.append({"draft_id": d["draft_id"], "rev": d.get("rev") or 1, "kind": d.get("kind"), "title": d.get("title"),
                       "question_text": d.get("question_text"), "block": block, "by_ai": bool(d.get("prompt_version")), "info": info, "pictures": len(d.get("images") or []),
                       "not_for": {a["account_id"]: why for a in accs if info and not block and (why := not_for(d, a["platform"]))}})
    return {
        "platforms": [{"key": p.key, "label": p.label, "way": p.way, "needs_origin": p.needs_origin, "key_fields": p.key_fields,
                       "origin_label": p.origin_label, "can_check": p.can_check, "takes_links": p.takes_links,
                       "takes_pictures": p.pictures, "updates": p.updates}
                      for p in PLATFORMS.values()],
        "accounts": [{**{k: v for k, v in a.items() if k not in ("day", "last_at", "auto_since", "replies")},
                      "day_used": accounts.used_today(a), "platform_label": PLATFORMS[a["platform"]].label,
                      "keys_ok": not PLATFORMS[a["platform"]].key_fields or keys.filled(a)} for a in accs],
        "drafts": drafts, "tasks": shown}
