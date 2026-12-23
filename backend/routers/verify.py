"""矛盾复核路由：只给事实审核员和管理员。客户、运营碰不到。"""
from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.collector.platforms import platform_label
from geo.utils.soft_delete import live
from geo.verify.queue import STATUSES, NotReviewable, decide, entries

from ..deps import ADMIN, FACT_REVIEWER, check_doc, check_product, require_role

router = APIRouter(prefix="/verify", tags=["verify"])

_REVIEW = require_role(ADMIN, FACT_REVIEWER)
PAGE = 100  # 一次最多给多少条，复核完再取下一批


@router.get("")
def get_queue(product_id: str = Query(...), status: Literal["pending", "waiting", "done", "closed"] = "pending",
              user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    check_product(product_id, user)
    rows = entries({"product_id": product_id})
    counts = Counter(r["status"] for r in rows)
    return {"counts": {s: counts[s] for s in STATUSES},
            "items": [{**r, "snapshot_id": str(r["snapshot_id"]), "platform_label": platform_label(r["platform"])}
                      for r in rows if r["status"] == status][:PAGE]}


class Decision(BaseModel):
    result: Literal["said_wrong", "not_wrong", "fact_wrong"]
    error_type: str | None = None
    note: str = ""


@router.post("/{review_id}")
def post_decision(review_id: str, d: Decision, user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    if not check_doc("review_queue", live({"_id": review_id}), user):
        raise HTTPException(status_code=404, detail="没有这条记录")
    try:
        decide(review_id, d.result, user, error_type=d.error_type, note=d.note)
    except NotReviewable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True}
