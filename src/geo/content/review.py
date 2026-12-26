"""内容的两人审核（docs/08 §5.1）：内容审核加事实审核，两项都通过、且不是同一个人，才能登记投放。评论的标准答案也用它（docs/30 §4）。

内容每改一次 rev 加一，两项审核都作废。审核时要带上看的是哪一版，防止把旧版本的意见算到新版本上。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ReturnDocument

from ..db import col
from ..facts.store import usable_facts
from ..facts.versions import fact_marks
from ..utils.soft_delete import audit, live
from .compare import changed_text
from .redlines import tips
from .verifier import verify_draft
from .voice import voice_of

KINDS = {"editor": "内容审核", "fact": "事实审核"}
UNREVIEWED: dict[str, Any] = {"rev": 1, "reviews": {}, "publishable": False}
FIELDS = ("title", "summary", "body_paragraphs")
DRAFTS = ("content_drafts", "draft_id")  # 审的东西在哪个集合、编号叫什么


class ReviewError(ValueError):
    """现在不能审核、修改或投放。接口层统一转 409。"""


class EditRejected(ValueError):
    """改后的内容没通过检查。接口层统一转 422。"""


def _marks(draft: dict[str, Any]) -> dict[str, str]:
    """引用的事实现在是什么内容。删了、不用了、过期了的不在里面。"""
    ids = draft.get("used_fact_ids")
    return fact_marks(usable_facts(draft.get("product_id"), fact_id={"$in": ids})) if ids else {}


def publish_block(draft: dict[str, Any]) -> str:
    """现在为什么不能投放；可以投放时返回空串。"""
    if draft.get("status") != "approved":
        return "内容还没写成，不能投放"
    reviews = draft.get("reviews") or {}
    todo = [label for kind, label in KINDS.items() if not (reviews.get(kind) or {}).get("ok")]
    if todo:
        return f"还差{'和'.join(todo)}通过"
    if reviews["editor"].get("by") == reviews["fact"].get("by"):
        return "两项审核不能是同一个人"
    if (reviews["fact"].get("fact_marks") or {}) != _marks(draft):
        return "引用的事实在审核以后改过，事实审核要重新做"
    return ""


def check_publishable(draft: dict[str, Any]) -> None:
    if why := publish_block(draft):
        raise ReviewError(f"还不能投放：{why}")


def version_of(item_id: str, rev: int, key: str = "draft_id") -> dict[str, Any]:
    """按编号和版本查。早期数据没有 rev，按第 1 版处理。"""
    return live({key: item_id, "rev": {"$in": [1, None]} if rev == 1 else rev})


def _store(item_id: str, rev: int, kind: str, record: dict[str, Any], where: tuple[str, str]) -> dict[str, Any] | None:
    """写一条审核。版本变了，或另一项是同一个人审的，就写不进去。"""
    other = next(k for k in KINDS if k != kind)
    return col(where[0]).find_one_and_update(
        {**version_of(item_id, rev, where[1]), "status": "approved", f"reviews.{other}.by": {"$ne": record["by"]}},
        {"$set": {f"reviews.{kind}": record}}, return_document=ReturnDocument.AFTER)


def review_draft(draft: dict[str, Any], kind: str, ok: bool, note: str, rev: int, user: dict[str, Any],
                 where: tuple[str, str] = DRAFTS) -> dict[str, Any]:
    (name, key), me = where, user["username"]
    item_id = draft[key]
    record = {"by": me, "at": datetime.now(timezone.utc), "ok": ok, "note": note.strip()}
    if kind == "fact":  # 记下看的是哪些内容，之后改了要重新审
        record["fact_marks"] = _marks(draft)
    saved = _store(item_id, rev, kind, record, where)
    if not saved:
        now = col(name).find_one(live({key: item_id})) or {}
        if now.get("status") != "approved":
            raise ReviewError("内容还没写成，不能审核")
        if (now.get("rev") or 1) != rev:
            raise ReviewError("内容刚被改过，请刷新后重新看一遍再审")
        raise ReviewError("同一个人不能审两项，请换一位同事审")
    publishable = not publish_block(saved)
    # 只在审核记录没有再变时写，避免用旧结果盖掉别人刚写的
    col(name).update_one({**version_of(item_id, rev, key), "reviews": saved["reviews"]},
                                     {"$set": {"publishable": publishable}})
    audit("draft_reviewed" if where == DRAFTS else "reply_answer_reviewed", actor=user, target=item_id, detail={"kind": kind, "ok": ok, "rev": rev, "note": note.strip()})
    return {key: item_id, "rev": rev, "reviews": saved["reviews"], "publishable": publishable}


def last_text(draft: dict[str, Any]) -> dict[str, Any] | None:
    """没写成的稿，最后一版写成什么样，给人接着改。一版都没有的返回空稿；不能由人接着写的返回 None。"""
    if draft.get("status") != "failed" or not draft.get("format") or not draft.get("question_text"):
        return None
    written = [s["out"] for s in draft.get("steps") or [] if s["step"] in ("write", "revise")]
    return {k: written[-1][k] for k in FIELDS} if written else {"title": "", "summary": "", "body_paragraphs": []}


def _by_hand(draft: dict[str, Any], new: dict[str, Any], rivals: list[str]) -> dict[str, Any]:
    """没写成的稿由人写完：过了程序检查就算写成。返回要一起存的字段。"""
    from .generator import pick_facts
    given, _ = pick_facts(draft["question_text"], draft["product_id"])
    planned = {i for s in draft.get("steps") or [] if s["step"] == "plan" for i in s["out"]["fact_ids"]}
    what = {**new, **{k: draft.get(k) for k in ("format", "question_text", "entity")}}
    # 先按提纲挑的事实查，人用了别的事实再按全部的查，这样「用到的事实」不会多出一堆
    for facts in filter(None, ([f for f in given if f["fact_id"] in planned], given)):
        ok, reasons = verify_draft({**what, "used_fact_ids": [f["fact_id"] for f in facts]}, facts, rivals=rivals, avoid=voice_of(draft["product_id"])["avoid"])
        if ok:
            return {"status": "approved", "used_fact_ids": [f["fact_id"] for f in facts], "fact_check_status": "pass", "absolutism_check": "pass",
                    "source_urls": sorted({f["source_url"] for f in facts if f.get("source_url")})}
    raise EditRejected("没有保存：" + "；".join(reasons if given else ["没有能用的已确认事实"]))


def _follow(images: list[dict[str, Any]], old: list[str], new: list[str]) -> list[dict[str, Any]]:
    """正文改了，配图跟着原来那一段走；那一段没有了就留在原来的位置。"""
    at = lambda n: new.index(old[n - 1]) + 1 if old[n - 1] in new else min(n, len(new))  # noqa: E731
    return sorted(({**x, "after": at(x["after"])} for x in images), key=lambda x: x["after"])


def edit_draft(draft: dict[str, Any], new: dict[str, Any], rev: int, user: dict[str, Any]) -> dict[str, Any]:
    """人工修改内容。重新跑一遍检查；真的改了，两项审核都作废。"""
    from .generator import rivals  # generator 用到本文件，放在这里避免循环导入
    if draft.get("kind") == "hub":
        raise ReviewError("专题要到「优化 › 专题」里改")
    unfinished = last_text(draft)
    if draft.get("status") != "approved" and unfinished is None:
        raise ReviewError("内容还没写成，不能修改")
    changed = [k for k in FIELDS if ((unfinished or draft).get(k) or "") != (new[k] or "")]
    if not changed and unfinished is None:
        return {"draft_id": draft["draft_id"], "rev": draft.get("rev") or 1}
    if not new["body_paragraphs"]:
        raise EditRejected("没有保存：正文不能为空")
    if unfinished is not None and not new["title"]:
        raise EditRejected("没有保存：标题不能为空")
    others = rivals(draft.get("product_id") or "")
    more = _by_hand(draft, new, others) if unfinished is not None else {}
    ids = more.get("used_fact_ids") or draft.get("used_fact_ids") or []
    facts = usable_facts(draft.get("product_id"), fact_id={"$in": ids})
    allowed, before = facts, draft.get("before") or {}
    text = changed_text(before, new)  # 改页面时只查改动的部分，新写的内容就是全文
    if before:  # 原页面里已有的数字可以留着
        allowed = [*facts, {"fact_id": "page", "fact": " ".join([before["title"], before["summary"], *before["body_paragraphs"]])}]
    cited = {"used_fact_ids": [f["fact_id"] for f in allowed], "question_text": draft.get("question_text"), "entity": draft.get("entity")}
    # 按稿型写的查整篇，字数、是不是罗列、看不看得出是谁写的也要合格；其他的只查这次写的字
    what = {**new, "format": draft["format"]} if draft.get("format") else {"body_paragraphs": [text]}
    ok, reasons = verify_draft({**what, **cited}, allowed, rivals=others, avoid=voice_of(draft.get("product_id"))["avoid"])
    if not ok:
        raise EditRejected("没有保存：" + "；".join(reasons))
    images = _follow(draft.get("images") or [], draft.get("body_paragraphs") or [], new["body_paragraphs"])
    done = col("content_drafts").update_one({**version_of(draft["draft_id"], rev), "status": draft["status"]}, {"$set": {
        **new, **more, **({"images": images} if images else {}), **UNREVIEWED, "rev": rev + 1, "tips": tips(text, facts), "edited_by": user["username"],
        "edited_at": datetime.now(timezone.utc)}})
    if not done.matched_count:
        raise ReviewError("内容刚被别人改过，请刷新后再改")
    audit("draft_edited", actor=user, target=draft["draft_id"], detail={"fields": changed, "rev": rev + 1, "by_hand": unfinished is not None})
    return {"draft_id": draft["draft_id"], "rev": rev + 1}
