"""抽检面板（ADR-002）：sample_flag=true 的 r4 分数列表 + 人工回填 + 一致率统计。

人工回填只写 manual_review 字段（追加，不改机器分值/判定）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from geo.db import col
from geo.scoring.engine import RULE_VERSION
from geo.utils.soft_delete import live

from ..deps import ADMIN, ANNOTATOR, FACT_REVIEWER, check_doc, check_product, require_role

router = APIRouter(prefix="/inspection", tags=["inspection"])
_REVIEW = require_role(ADMIN, FACT_REVIEWER, ANNOTATOR)


def _score_query(product_id: str) -> dict[str, Any]:
    return live({"rule_version": RULE_VERSION, "product_id": product_id, "sample_flag": True})


@router.get("")
def get_sampled(product_id: str = Query(...),
                user: dict = Depends(_REVIEW)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    out = []
    for s in col("scores").find(_score_query(product_id)).sort("computed_at", -1):
        snap_query: dict[str, Any] = {"_id": s.get("snapshot_id"), "product_id": product_id}
        if s.get("question_id") is not None:
            snap_query["question_id"] = s["question_id"]
        snap = col("eval_snapshots").find_one(live(snap_query)) or {}
        q = {}
        if snap:
            q = col("questions").find_one(live({
                "question_id": snap.get("question_id"),
                "product_id": {"$in": [product_id, None]},
                "question_set_version": snap.get("question_set_version"),
            })) or {}
        out.append({
            "snapshot_id": str(s.get("snapshot_id")),
            "question": q.get("text", ""),
            "brand_word": s.get("brand_word"),
            "total_score": s.get("total_score"),
            "dimensions": {k: {kk: v.get(kk) for kk in ("score", "category", "rank", "method", "rank_method")}
                           for k, v in (s.get("dimensions") or {}).items()},
            "acc_items": s.get("acc_items", []),
            "computed_at": str(s.get("computed_at")),
            "answer_excerpt": (snap.get("raw_answer_full") or "")[:600],
            "manual_review": s.get("manual_review"),
        })
    return out


class ReviewIn(BaseModel):
    agree: bool
    category: str | None = None
    note: str | None = None


@router.post("/{snapshot_id}")
def post_review(snapshot_id: str, r: ReviewIn,
                user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    review = {"agree": r.agree, "note": (r.note or "")[:500],
              "reviewed_at": datetime.now(timezone.utc)}
    if r.category:
        review["category"] = r.category
    key: Any = snapshot_id
    try:
        key = ObjectId(snapshot_id)
    except InvalidId:
        pass
    target = {"$or": [{"snapshot_id": key}, {"snapshot_id": snapshot_id}], "rule_version": RULE_VERSION}
    check_doc("scores", target, user)
    res = col("scores").update_one(target,
                                   {"$set": {"manual_review": review}})
    return {"ok": res.matched_count > 0}


@router.get("/stats")
def get_stats(product_id: str = Query(...),
              user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    check_product(product_id, user)
    docs = list(col("scores").find(_score_query(product_id),
                                   {"manual_review.agree": 1}))
    sampled = len(docs)
    reviewed = [d for d in docs if d.get("manual_review")]
    agree = sum(1 for d in reviewed if d["manual_review"].get("agree"))
    return {"sampled": sampled, "reviewed": len(reviewed), "agree": agree,
            "disagree": len(reviewed) - agree,
            "agreement_rate": round(agree / len(reviewed), 4) if reviewed else None}
