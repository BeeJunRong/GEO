"""抽检面板（ADR-002）：sample_flag=true 的 r4 分数列表 + 人工回填 + 一致率统计。

人工回填只写 manual_review 字段（追加，不改机器分值/判定）。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from geo.collector.platforms import platform_label
from geo.db import col
from geo.scoring.engine import RULE_VERSION
from geo.scoring.persist import reviewed
from geo.utils.soft_delete import audit, live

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
            "platform_label": platform_label(s["platform"]),
            "brand_word": s.get("brand_word"),
            "total_score": s.get("total_score"),
            "dimensions": {k: {kk: v.get(kk) for kk in ("score", "category", "rank", "method", "rank_method")}
                           for k, v in (s.get("dimensions") or {}).items()},
            "acc_items": s.get("acc_items", []),
            "computed_at": str(s.get("computed_at")),
            "answer_excerpt": (snap.get("raw_answer_full") or "")[:600],
            "manual_review": s.get("manual_review"),
            "stale": bool(s.get("manual_review")) and not reviewed(s),  # 看过之后又重新打过分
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
              "reviewed_at": datetime.now(timezone.utc), "by": user["username"]}
    if r.category:
        review["category"] = r.category
    key: Any = snapshot_id
    try:
        key = ObjectId(snapshot_id)
    except InvalidId:
        pass
    target = {"$or": [{"snapshot_id": key}, {"snapshot_id": snapshot_id}], "rule_version": RULE_VERSION}
    check_doc("scores", target, user)
    found = col("scores").update_one(target, {"$set": {"manual_review": review}}).matched_count > 0
    if found:
        audit("score_reviewed", actor=user, target=snapshot_id, detail={"agree": r.agree, "category": r.category})
    return {"ok": found}


@router.get("/stats")
def get_stats(product_id: str = Query(...),
              user: dict = Depends(_REVIEW)) -> list[dict[str, Any]]:
    """每个平台一行：网页和官方 API 的结果不能合成一个一致率。"""
    check_product(product_id, user)
    by_platform: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in col("scores").find(_score_query(product_id), {"platform": 1, "manual_review": 1, "computed_at": 1}):
        by_platform[d["platform"]].append(d)
    out = []
    for platform, docs in sorted(by_platform.items()):
        done = [d for d in docs if reviewed(d)]
        agree = sum(1 for d in done if d["manual_review"].get("agree"))
        out.append({"platform_label": platform_label(platform), "sampled": len(docs), "reviewed": len(done), "agree": agree,
                    "disagree": len(done) - agree,
                    "stale": sum(bool(d.get("manual_review")) for d in docs) - len(done),
                    "agreement_rate": round(agree / len(done), 4) if done else None})
    return out

