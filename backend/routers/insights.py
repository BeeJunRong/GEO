"""看结果：回答浏览、可见度、竞品。docs/31 §2。"""
from __future__ import annotations

from typing import Any, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.report import answers, metrics, rivals

from ..deps import ADMIN, OPERATOR, STAFF, check_doc, check_product, require_role

router = APIRouter(tags=["insights"])


@router.get("/answers")
def get_answers(version: str = "formal", platform: str | None = None, collect_round: int | None = None, question_id: str | None = None,
                show: Literal[answers.SHOW] = "all", text: str = "", page: int = 1, product_id: str = Query(...),
                user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return answers.browse(version, product_id, platform=platform, collect_round=collect_round, question_id=question_id,
                          show=show, text=text.strip(), page=page)


@router.get("/answers/{snapshot_id}")
def get_answer(snapshot_id: str, user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    try:
        doc = check_doc("eval_snapshots", {"_id": ObjectId(snapshot_id), "deleted_at": None}, user)
    except InvalidId:
        doc = None
    if not doc:
        raise HTTPException(status_code=404, detail="没有这条回答，可能已经删除")
    return answers.detail(doc)


@router.get("/visibility")
def get_visibility(version: str = "formal", common: bool = False, product_id: str = Query(...),
                   user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return metrics.visibility(version, product_id, common=common)


@router.get("/visibility/samples")
def visibility_samples(product_id: str, platform: str, collect_round: int,
                       metric: Literal["mention", "first", "recommend"], common: bool = False,
                       user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    from geo.collector.platforms import PLATFORMS
    from geo.utils.snapshots import finished_rounds
    if platform not in PLATFORMS:
        raise HTTPException(422, "未知平台")
    rounds = finished_rounds("formal", platform, product_id)
    if collect_round not in rounds:
        raise HTTPException(404, "找不到已完成轮次")
    rows = metrics.rows_of("formal", platform, collect_round, product_id)
    if common:
        ids = set.intersection(*(set(metrics.round_metrics("formal", platform, n, product_id)["questions"]) for n in rounds))
        rows = [r for r in rows if r["snapshot"]["question_id"] in ids]
    pairs = metrics.metric_samples(rows, metric)
    return {"n": len(pairs), "k": sum(hit for _, hit in pairs),
            "items": [{"id": str(r["snapshot"]["_id"]), "hit": hit,
                       "question": (r["question"] or {}).get("text") or r["snapshot"]["question_id"],
                       "repeat": r["snapshot"].get("repeat_idx", 1)} for r, hit in pairs]}


@router.get("/rivals")
def get_rivals(version: str = "formal", product_id: str = Query(...),
               user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return rivals.overview(version, product_id)


class Rival(BaseModel):
    name: str
    aliases: list[str] = []
    domains: list[str] = []


class RivalsIn(BaseModel):
    product_id: str
    domains: list[str] = []  # 我们自己的官网
    rivals: list[Rival] = []


@router.put("/rivals")
def put_rivals(r: RivalsIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(r.product_id, user)
    try:
        return rivals.save(r.product_id, r.domains, [x.model_dump() for x in r.rivals], user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
