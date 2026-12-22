"""内容路由：写新内容、改有问题的一段、草稿对比与两人审核、待补队列。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.content.compare import diff_rows
from geo.content.generator import generate_for_gap
from geo.content.patch import patch_for_gap
from geo.content.review import edit_draft, publish_block, review_draft
from geo.db import col
from geo.utils.soft_delete import audit, live

from ..deps import ADMIN, ANNOTATOR, EDITOR, FACT_REVIEWER, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/content", tags=["content"])

_DRAFT = require_role(ADMIN, EDITOR)  # 草稿生成/编辑/删除
_VIEW = require_role(ADMIN, EDITOR, FACT_REVIEWER)  # 看草稿、审核
_REVIEWERS = {"editor": (ADMIN, EDITOR), "fact": (ADMIN, FACT_REVIEWER)}  # 哪项审核归谁
_PENDING = require_role(ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR)  # 待补队列处理


@router.post("/generate")
def post_generate(gap_id: str, entity: str = "", product_id: str = Query(...),
                  user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    check_product(product_id, user)
    check_doc("gap_reports", {"report_id": gap_id}, user)
    try:  # 实体缺省取产品名（产品即品牌）
        return generate_for_gap(gap_id, entity=entity or None, product_id=product_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/patch")
def post_patch(gap_id: str, product_id: str = Query(...), user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    """按查出来的原因改自己的页面，只改有问题的一段。"""
    check_product(product_id, user)
    try:
        res = patch_for_gap(gap_id, product_id=product_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="缺口不存在") from exc
    audit("content_patched", actor=user, target=gap_id, detail={"status": res["status"], "draft_id": res.get("draft_id")})
    return res


def _state(d: dict[str, Any]) -> dict[str, Any]:
    """审核状态，早期草稿没有这几个字段。block 是现在不能投放的原因，空串表示可以。"""
    block = publish_block(d)
    return {"rev": d.get("rev") or 1, "reviews": d.get("reviews") or {}, "publishable": not block, "block": block}


@router.get("/drafts")
def get_drafts(product_id: str = Query(...),
               user: dict = Depends(_VIEW)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ds = list(col("content_drafts").find(live({"product_id": {"$in": [product_id, None]}}), {"before": 0}).sort("created_at", -1))
    for d in ds:
        d["_id"] = str(d["_id"])
        d.update(_state(d))
    return ds


def _draft(draft_id: str, user: dict) -> dict[str, Any]:
    d = check_doc("content_drafts", live({"draft_id": draft_id}), user)
    if not d:
        raise HTTPException(status_code=404, detail="草稿不存在或已删除")
    return d


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, user: dict = Depends(_VIEW)) -> dict[str, Any]:
    """一份草稿的全文、逐段对比和引用的事实。新写的内容没有改前，对比里左边是空的。"""
    d = _draft(draft_id, user)
    facts = col("brand_facts").find(live({"fact_id": {"$in": d.get("used_fact_ids") or []}}),
                                    {"_id": 0, "fact_id": 1, "fact": 1, "source_url": 1})
    return {**d, "_id": str(d["_id"]), **_state(d), "rows": diff_rows(d.get("before") or {}, d), "facts": list(facts)}


class EditIn(BaseModel):
    rev: int
    title: str
    summary: str
    body_paragraphs: list[str]


@router.put("/drafts/{draft_id}")
def put_draft(draft_id: str, e: EditIn, user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    new = {"title": e.title.strip(), "summary": e.summary.strip(),
           "body_paragraphs": [p.strip() for p in e.body_paragraphs if p.strip()]}
    return edit_draft(_draft(draft_id, user), new, e.rev, user)


class ReviewIn(BaseModel):
    kind: Literal["editor", "fact"]
    ok: bool
    rev: int  # 看的是哪一版
    note: str = ""


@router.post("/drafts/{draft_id}/review")
def post_review(draft_id: str, r: ReviewIn, user: dict = Depends(_VIEW)) -> dict[str, Any]:
    if user["role"] not in _REVIEWERS[r.kind]:
        raise HTTPException(status_code=403, detail="你的角色不能做这项审核")
    return review_draft(_draft(draft_id, user), r.kind, r.ok, r.note, r.rev, user)


@router.get("/pending")
def get_pending(product_id: str = Query(...),
                user: dict = Depends(_PENDING)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ps = list(col("pending_facts").find(live({"status": "pending",
                                              "product_id": {"$in": [product_id, None]}})))
    for p in ps:
        p["_id"] = str(p["_id"])
    return ps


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