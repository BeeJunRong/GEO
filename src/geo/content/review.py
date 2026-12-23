"""内容双审核门：内容编辑 + 事实审核员均通过后才可投放或部署。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live

REVIEW_TYPES = ("content", "fact")


def _approved(draft: dict[str, Any], review_type: str) -> bool:
    return ((draft.get("reviews") or {}).get(review_type) or {}).get("decision") == "approved"


def is_publishable(draft: dict[str, Any]) -> bool:
    """机器校验通过不等于人工审核通过。"""
    return draft.get("status") == "approved" and all(_approved(draft, kind) for kind in REVIEW_TYPES)


def ensure_publishable(draft: dict[str, Any] | None) -> None:
    if not draft:
        raise ValueError("draft not found")
    if not is_publishable(draft):
        raise ValueError("draft requires both content and fact review approval")


def review_draft(draft_id: str, review_type: str, decision: str, *,
                 actor: dict[str, Any], note: str = "") -> dict[str, Any]:
    """记录一类人工审核，并根据两类结果更新 draft.status。"""
    if review_type not in REVIEW_TYPES:
        raise ValueError(f"invalid review_type: {review_type}")
    if decision not in {"approved", "rejected"}:
        raise ValueError(f"invalid decision: {decision}")

    draft = col("content_drafts").find_one(live({"draft_id": draft_id}))
    if not draft:
        raise ValueError("draft not found")
    if draft.get("status") not in {"pending_review", "approved"}:
        raise ValueError(f"draft is not awaiting review: {draft.get('status')}")

    reviews = dict(draft.get("reviews") or {})
    reviews[review_type] = {
        "decision": decision,
        "reviewer": actor.get("username"),
        "role": actor.get("role"),
        "reviewed_at": datetime.now(timezone.utc),
        "note": (note or "")[:500],
    }
    update: dict[str, Any] = {"reviews": reviews}
    if decision == "rejected":
        update["status"] = "rejected"
    elif all(_approved({"reviews": reviews}, kind) for kind in REVIEW_TYPES):
        update["status"] = "approved"
    else:
        update["status"] = "pending_review"

    col("content_drafts").update_one({"_id": draft["_id"]}, {"$set": update})
    audit("content_reviewed", actor=actor, target=draft_id,
          detail={"review_type": review_type, "decision": decision, "status": update["status"]})
    return {"draft_id": draft_id, "status": update["status"], "reviews": reviews}
