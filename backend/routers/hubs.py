"""专题：把官网上讲同一件事的文章收成一页。docs/29 §14。审核在稿件页，发布在发布页，和别的稿一样。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.content import hubs
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/hubs", tags=["hubs"])
_WRITE = require_role(ADMIN, EDITOR)


class HubIn(BaseModel):
    title: str = Field(max_length=100)
    summary: str = Field("", max_length=500)
    body_paragraphs: list[str] = Field(max_length=30)
    record_ids: list[str] = Field(max_length=100)
    every: int


class NewHub(HubIn):
    product_id: str


class HubChange(HubIn):
    rev: int


def _hub(draft_id: str, user: dict) -> dict[str, Any]:
    if not (hub := check_doc("content_drafts", live({"draft_id": draft_id, "kind": hubs.HUB}), user)):
        raise HTTPException(status_code=404, detail="专题不存在或已删除")
    return hub


@router.get("")
def get_hubs(product_id: str = Query(...), user: dict = Depends(require_role(ADMIN, OPERATOR, EDITOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return hubs.board(product_id)


@router.post("")
def post_hub(b: NewHub, user: dict = Depends(_WRITE)) -> dict[str, Any]:
    check_product(b.product_id, user)
    return {"draft_id": hubs.create(b.product_id, b.model_dump(), user)["draft_id"]}


@router.put("/{draft_id}")
def put_hub(draft_id: str, b: HubChange, user: dict = Depends(_WRITE)) -> dict[str, Any]:
    return {"rev": hubs.update(_hub(draft_id, user), b.rev, b.model_dump(), user)}


@router.post("/{draft_id}/seen")
def post_seen(draft_id: str, user: dict = Depends(_WRITE)) -> dict[str, Any]:
    """看过了，不用改。"""
    hubs.seen(_hub(draft_id, user), user)
    return {"ok": True}
