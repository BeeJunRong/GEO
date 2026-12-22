"""内容生成路由：触发生成 + 草稿列表 + 待补队列。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from geo.content.generator import generate_for_gap
from geo.db import col

from ..deps import ADMIN, ANNOTATOR, EDITOR, FACT_REVIEWER, OPERATOR, require_role

router = APIRouter(prefix="/content", tags=["content"])

_DRAFT = require_role(ADMIN, EDITOR)  # 草稿生成/编辑/删除
_PENDING = require_role(ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR)  # 待补队列处理


@router.post("/generate")
def post_generate(gap_id: str, entity: str = "华为手机",
                  user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    return generate_for_gap(gap_id, entity=entity)


@router.get("/drafts")
def get_drafts(user: dict = Depends(_DRAFT)) -> list[dict[str, Any]]:
    ds = list(col("content_drafts").find())
    for d in ds:
        d["_id"] = str(d["_id"])
    return ds


@router.get("/pending")
def get_pending(user: dict = Depends(_PENDING)) -> list[dict[str, Any]]:
    ps = list(col("pending_facts").find({"status": "pending"}))
    for p in ps:
        p["_id"] = str(p["_id"])
    return ps


@router.delete("/{draft_id}")
def delete_draft(draft_id: str, user: dict = Depends(_DRAFT)) -> dict:
    col("content_drafts").delete_one({"draft_id": draft_id})
    return {"ok": True}


@router.delete("/pending/{pending_id}")
def delete_pending(pending_id: str, user: dict = Depends(_PENDING)) -> dict:
    col("pending_facts").delete_one({"pending_id": pending_id})
    return {"ok": True}