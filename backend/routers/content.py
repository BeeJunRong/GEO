"""内容生成路由：触发生成 + 草稿列表 + 待补队列。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.content.generator import generate_for_gap
from geo.content.review import review_draft
from geo.db import col
from geo.utils.soft_delete import live

from ..deps import ADMIN, ANNOTATOR, EDITOR, FACT_REVIEWER, OPERATOR, check_doc, check_product, current_user, require_role

router = APIRouter(prefix="/content", tags=["content"])

_DRAFT = require_role(ADMIN, EDITOR)  # 草稿生成/编辑/删除
_DRAFT_READ = require_role(ADMIN, EDITOR, FACT_REVIEWER)  # 审核员也需读取草稿
_PENDING = require_role(ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR)  # 待补队列处理


class ReviewIn(BaseModel):
    review_type: str
    decision: str
    note: str = ""


@router.post("/generate")
def post_generate(gap_id: str, entity: str = "", product_id: str = Query(...),
                  user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    check_product(product_id, user)
    check_doc("gap_reports", {"report_id": gap_id}, user)
    try:  # 实体缺省取产品名（产品即品牌）
        return generate_for_gap(gap_id, entity=entity or None, product_id=product_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/drafts")
def get_drafts(product_id: str = Query(...),
               user: dict = Depends(_DRAFT_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ds = list(col("content_drafts").find(live({"product_id": {"$in": [product_id, None]}})))
    for d in ds:
        d["_id"] = str(d["_id"])
    return ds


@router.get("/pending")
def get_pending(product_id: str = Query(...),
                user: dict = Depends(_PENDING)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ps = list(col("pending_facts").find(live({"status": "pending",
                                              "product_id": {"$in": [product_id, None]}})))
    for p in ps:
        p["_id"] = str(p["_id"])
    return ps


@router.post("/drafts/{draft_id}/review")
def post_review(draft_id: str, b: ReviewIn,
                user: dict = Depends(current_user)) -> dict:
    if b.review_type not in {"content", "fact"} or b.decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=422, detail="invalid review type or decision")
    draft = check_doc("content_drafts", live({"draft_id": draft_id}), user)
    if not draft:
        raise HTTPException(status_code=404, detail="draft not found")
    allowed = {ADMIN, EDITOR} if b.review_type == "content" else {ADMIN, FACT_REVIEWER}
    if user["role"] not in allowed:
        raise HTTPException(status_code=403, detail="无权执行该审核")
    try:
        return review_draft(draft_id, b.review_type, b.decision, actor=user, note=b.note)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/{draft_id}")
def delete_draft(draft_id: str, product_id: str = Query(...),
                 user: dict = Depends(_DRAFT)) -> dict:
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("content_drafts", {"draft_id": draft_id,
                                            "product_id": {"$in": [product_id, None]}},
                         actor=user, action="delete_draft", target=draft_id)
    return {"ok": marked > 0}


@router.delete("/pending/{pending_id}")
def delete_pending(pending_id: str, product_id: str = Query(...),
                   user: dict = Depends(_PENDING)) -> dict:
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("pending_facts", {"pending_id": pending_id,
                                           "product_id": {"$in": [product_id, None]}},
                         actor=user, action="delete_pending_fact", target=pending_id)
    return {"ok": marked > 0}