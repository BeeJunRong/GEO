"""投放登记路由。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.publish.records import register_publish
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, check_doc, check_product, require_role

router = APIRouter(prefix="/publish", tags=["publish"])
_PUB = require_role(ADMIN, EDITOR)


class PubIn(BaseModel):
    draft_id: str
    channel: str
    published_url: str
    owner: str


@router.post("")
def post_publish(p: PubIn, user: dict = Depends(_PUB)) -> dict[str, Any]:
    draft = check_doc("content_drafts", live({"draft_id": p.draft_id}), user)
    if not draft:
        raise HTTPException(status_code=404, detail="草稿不存在或已删除")
    try:
        return register_publish(p.draft_id, p.channel, p.published_url, p.owner)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/{record_id}")
def delete_publish(record_id: str, product_id: str = Query(...),
                   user: dict = Depends(_PUB)) -> dict:
    from geo.db import col
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("publish_records", {"record_id": record_id,
                                             "product_id": {"$in": [product_id, None]}},
                         actor=user, action="delete_publish", target=record_id)
    return {"ok": marked > 0}


@router.get("")
def list_publish(product_id: str = Query(...),
                 user: dict = Depends(_PUB)) -> list[dict[str, Any]]:
    from geo.db import col
    check_product(product_id, user)
    rs = list(col("publish_records").find(live({"product_id": {"$in": [product_id, None]}}))
              .sort("published_at", -1))
    for r in rs:
        r["_id"] = str(r["_id"])
    return rs