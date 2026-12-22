"""投放登记路由。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from geo.publish.records import register_publish

from ..deps import ADMIN, EDITOR, require_role

router = APIRouter(prefix="/publish", tags=["publish"])
_PUB = require_role(ADMIN, EDITOR)


class PubIn(BaseModel):
    draft_id: str
    channel: str
    published_url: str
    owner: str


@router.post("")
def post_publish(p: PubIn, user: dict = Depends(_PUB)) -> dict[str, Any]:
    return register_publish(p.draft_id, p.channel, p.published_url, p.owner)


@router.delete("/{record_id}")
def delete_publish(record_id: str, user: dict = Depends(_PUB)) -> dict:
    from geo.db import col
    col("publish_records").delete_one({"record_id": record_id})
    return {"ok": True}


@router.get("")
def list_publish(user: dict = Depends(_PUB)) -> list[dict[str, Any]]:
    from geo.db import col
    rs = list(col("publish_records").find().sort("published_at", -1))
    for r in rs:
        r["_id"] = str(r["_id"])
    return rs