"""内容生成路由：触发生成 + 草稿列表 + 待补队列。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from geo.content.generator import generate_for_gap
from geo.db import col

from ..deps import ADMIN, ANNOTATOR, EDITOR, FACT_REVIEWER, OPERATOR, check_product, require_role

router = APIRouter(prefix="/content", tags=["content"])

_DRAFT = require_role(ADMIN, EDITOR)  # 草稿生成/编辑/删除
_PENDING = require_role(ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR)  # 待补队列处理


@router.post("/generate")
def post_generate(gap_id: str, entity: str = "", product_id: str = "p-huawei-phone",
                  user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    check_product(product_id, user)
    if not entity:  # 实体默认取产品名（产品即品牌）
        prod = col("products").find_one({"product_id": product_id})
        entity = (prod or {}).get("name") or "华为手机"
    return generate_for_gap(gap_id, entity=entity, product_id=product_id)


@router.get("/drafts")
def get_drafts(product_id: str = "p-huawei-phone",
               user: dict = Depends(_DRAFT)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ds = list(col("content_drafts").find({"product_id": {"$in": [product_id, None]}}))
    for d in ds:
        d["_id"] = str(d["_id"])
    return ds


@router.get("/pending")
def get_pending(product_id: str = "p-huawei-phone",
                user: dict = Depends(_PENDING)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ps = list(col("pending_facts").find({"status": "pending",
                                         "product_id": {"$in": [product_id, None]}}))
    for p in ps:
        p["_id"] = str(p["_id"])
    return ps


@router.delete("/{draft_id}")
def delete_draft(draft_id: str, product_id: str = "p-huawei-phone",
                 user: dict = Depends(_DRAFT)) -> dict:
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("content_drafts", {"draft_id": draft_id,
                                            "product_id": {"$in": [product_id, None]}},
                         actor=user, action="delete_draft", target=draft_id)
    return {"ok": marked > 0}


@router.delete("/pending/{pending_id}")
def delete_pending(pending_id: str, product_id: str = "p-huawei-phone",
                   user: dict = Depends(_PENDING)) -> dict:
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("pending_facts", {"pending_id": pending_id,
                                           "product_id": {"$in": [product_id, None]}},
                         actor=user, action="delete_pending_fact", target=pending_id)
    return {"ok": marked > 0}