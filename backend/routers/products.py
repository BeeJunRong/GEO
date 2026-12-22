"""公司/产品路由（docs/19）：列表 + 新建。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from geo.db import col

from ..deps import ADMIN, current_user, require_role

router = APIRouter(prefix="/products", tags=["products"])


@router.get("")
def list_products(user: dict = Depends(current_user)) -> list[dict[str, Any]]:
    ps = list(col("products").find())
    comps = {c["company_id"]: c for c in col("companies").find()}
    for p in ps:
        p["_id"] = str(p["_id"])
        p["company_name"] = comps.get(p.get("company_id"), {}).get("name")
    if user["role"] != ADMIN:  # 非 admin 只见授权产品
        ps = [p for p in ps if p["product_id"] in (user.get("products") or [])]
    return ps


@router.get("/companies")
def list_companies(user: dict = Depends(current_user)) -> list[dict[str, Any]]:
    cs = list(col("companies").find())
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.delete("/{product_id}")
def delete_product(product_id: str,
                   user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """删除产品 + 级联删除该产品的业务数据（域隔离）。"""
    col("products").delete_one({"product_id": product_id})
    colls = ["questions", "brand_facts", "doc_chunks", "documents", "eval_snapshots",
             "scores", "gap_reports", "content_drafts", "pending_facts", "publish_records",
             "retest_comparisons", "report_runs"]
    for name in colls:
        col(name).delete_many({"product_id": product_id})
    return {"ok": True}


class ProdIn(BaseModel):
    company_id: str | None = None
    name: str
    category: str = "手机"


@router.post("")
def create_product(p: ProdIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    cid = p.company_id
    if not cid:
        c = col("companies").find_one() or {}
        cid = c.get("company_id")
        if not cid:
            cid = f"c-{uuid.uuid4().hex[:8]}"
            col("companies").insert_one({"company_id": cid, "name": "默认公司",
                                         "created_at": datetime.now(timezone.utc)})
    doc = {"product_id": f"p-{uuid.uuid4().hex[:8]}", "company_id": cid, "name": p.name,
           "category": p.category, "status": "active", "created_at": datetime.now(timezone.utc)}
    col("products").insert_one(doc)
    doc["_id"] = str(doc.get("_id", ""))
    return doc