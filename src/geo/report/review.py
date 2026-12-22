"""交付审核：报表和复测对比都要管理员审核通过，客户才看得到，通过后可以撤回。"""
from __future__ import annotations

from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live, now

APPROVED = {"review.status": "approved"}
# 客户能看到的报表。旧报表没有这两个字段，自然查不到
CLIENT_REPORT = {"audience": "client", **APPROVED}

_FROM = {"approved": ["draft", "withdrawn"], "withdrawn": ["approved"]}  # 目标状态 -> 可以从哪些状态过来


class ReviewConflict(ValueError):
    """当前状态不能这样改。"""


def set_review(collection: str, query: dict[str, Any], status: str, *, actor: dict[str, Any],
               note: str = "", action: str) -> dict[str, Any]:
    """通过或撤回。编号不存在抛 KeyError；内部版、状态不对抛 ReviewConflict。"""
    target = next(iter(query.values()))
    if not col(collection).find_one(live(query)):
        raise KeyError(target)
    allowed = {**query, "review.status": {"$in": _FROM[status]}}
    if collection == "report_runs":
        allowed["audience"] = "client"
    review = {"status": status, "by": actor.get("username"), "at": now(), "note": note[:500]}
    if not col(collection).update_one(live(allowed), {"$set": {"review": review}}).modified_count:
        raise ReviewConflict("现在不能这样操作：内部版和旧数据不能给客户看，已通过的才能撤回")
    audit(action, actor=actor, target=target, detail={"status": status, "note": note[:500]})
    return review
