"""标准答案库（docs/30 §4）。两人审核和稿子用同一套代码；能不能用每次现查，事实变了或过期就不能用。"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

from ..content.review import UNREVIEWED, publish_block, review_draft
from ..db import col
from ..facts.store import usable_facts
from ..jobs.quota import BEIJING
from ..publish.accounts import BadInput, PublishError
from ..utils.soft_delete import audit, live
from .judge import check
from .kinds import ANSWERABLE, KINDS

FIELDS = ("type", "question", "about", "text", "used_fact_ids", "valid_from", "valid_to")
WHERE = ("reply_answers", "answer_id")


def now() -> datetime:
    return datetime.now(timezone.utc)


def _checked(product_id: str, new: dict[str, Any]) -> dict[str, Any]:
    new = {**{k: new[k].strip() if isinstance(new[k], str) else new[k] for k in FIELDS}, "used_fact_ids": list(dict.fromkeys(new["used_fact_ids"]))}
    if new["type"] not in ANSWERABLE:
        raise BadInput(f"这一类不能写标准答案。能写的：{'、'.join(KINDS[k].label for k in ANSWERABLE)}")
    if not new["question"]:
        raise BadInput("写一下这条答案回答的是什么问题")
    try:
        first, last = date.fromisoformat(new["valid_from"]), date.fromisoformat(new["valid_to"])
    except ValueError:
        raise BadInput("生效和到期日期都要填") from None
    if last < first or last < now().astimezone(BEIJING).date():
        raise BadInput("到期日期不能早于生效日期，也不能早于今天")
    ids = new["used_fact_ids"]
    if why := check(new["text"], ids, usable_facts(product_id, fact_id={"$in": ids}) if ids else []):
        raise BadInput(f"没有保存：{why}")
    return new


def create(product_id: str, new: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    # status 是两人审核那边要看的，「写好了」的意思
    doc = {"answer_id": f"ra-{uuid.uuid4().hex[:8]}", "product_id": product_id, **_checked(product_id, new), "status": "approved", **UNREVIEWED,
           "stopped": None, "created_at": now(), "created_by": user["username"]}
    col("reply_answers").insert_one(doc)
    audit("reply_answer_added", actor=user, target=doc["answer_id"], detail={k: doc[k] for k in FIELDS})
    return doc


def _next_version(answer: dict[str, Any], rev: int, change: dict[str, Any]) -> bool:
    """换成新的一版，两项审核都作废。版本对不上就没换成。"""
    return bool(col("reply_answers").update_one(live({"answer_id": answer["answer_id"], "rev": rev}),
                                                {"$set": {**change, **UNREVIEWED, "rev": rev + 1}}).matched_count)


def edit(answer: dict[str, Any], new: dict[str, Any], rev: int, user: dict[str, Any]) -> int:
    new = _checked(answer["product_id"], new)
    if all(new[k] == answer[k] for k in FIELDS):
        return answer["rev"]
    if not _next_version(answer, rev, {**new, "stopped": None, "edited_by": user["username"], "edited_at": now()}):
        raise PublishError("这条答案刚被别人改过，请刷新后再改")
    audit("reply_answer_edited", actor=user, target=answer["answer_id"], detail={**{k: new[k] for k in FIELDS}, "rev": rev + 1})
    return rev + 1


def stop(answer: dict[str, Any], reason: str, user: dict[str, Any]) -> None:
    """停用：审核作废，要重新两人审核才能再用。"""
    if not reason.strip():
        raise PublishError("停用要写原因")
    if not _next_version(answer, answer["rev"], {"stopped": {"reason": reason.strip(), "by": user["username"], "at": now()}}):
        raise PublishError("这条答案刚被别人改过，请刷新后再看")
    audit("reply_answer_stopped", actor=user, target=answer["answer_id"], detail={"reason": reason.strip(), "rev": answer["rev"] + 1})


def review(answer: dict[str, Any], kind: str, ok: bool, note: str, rev: int, user: dict[str, Any]) -> dict[str, Any]:
    return review_draft(answer, kind, ok, note, rev, user, WHERE)


def block(answer: dict[str, Any]) -> str:
    """现在为什么不能用；可以用时返回空串。"""
    today = now().astimezone(BEIJING).date().isoformat()
    if today < answer["valid_from"]:
        return f"{answer['valid_from']} 才生效"
    if today > answer["valid_to"]:
        return f"{answer['valid_to']} 到期了"
    return publish_block(answer)


def usable(product_id: str, kind: str) -> list[dict[str, Any]]:
    return [a for a in col("reply_answers").find(live({"product_id": product_id, "type": kind})).sort("created_at", 1) if not block(a)]


def listed(product_id: str) -> list[dict[str, Any]]:
    """页面用的，带引用的事实和现在能不能用。"""
    out = []
    for a in col("reply_answers").find(live({"product_id": product_id}), {"_id": 0}).sort("created_at", -1):
        facts = col("brand_facts").find(live({"fact_id": {"$in": a["used_fact_ids"]}, "product_id": product_id}), {"_id": 0, "fact_id": 1, "fact": 1})
        out.append({**a, "stopped": a.get("stopped"), "type_label": KINDS[a["type"]].label, "block": block(a), "facts": list(facts)})
    return out
