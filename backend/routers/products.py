"""公司/产品路由（docs/19）：列表 + 新建。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from geo.db import col

from ..deps import ADMIN, current_user, require_role

router = APIRouter(prefix="/products", tags=["products"])


@router.get("")
def list_products(user: dict = Depends(current_user)) -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    ps = list(col("products").find(live({})))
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


PRODUCT_CASCADE = ["questions", "brand_facts", "doc_chunks", "documents", "eval_snapshots",
                   "scores", "gap_reports", "content_drafts", "pending_facts", "publish_records",
                   "retest_comparisons", "report_runs"]


@router.delete("/{product_id}")
def delete_product(product_id: str, confirm: bool = False,
                   user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """软删产品 + 级联软删业务数据（可恢复 deleted_at）。confirm=true 才物理清除。"""
    from geo.utils.soft_delete import audit, purge, soft_delete_many
    if confirm:
        counts = {name: purge(name, {"product_id": product_id}) for name in PRODUCT_CASCADE}
        counts["products"] = purge("products", {"product_id": product_id})
        audit("purge_product", actor=user, target=product_id, detail=counts)
        return {"ok": True, "purged": counts}
    counts = soft_delete_many(["products"] + PRODUCT_CASCADE, {"product_id": product_id},
                              actor=user, action="delete_product", target=product_id)
    return {"ok": True, "soft_deleted": counts}


class ProdIn(BaseModel):
    company_id: str | None = None
    name: str
    category: str = "手机"
    match: dict[str, Any] | None = None
    competitors: list[str] | None = None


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
    match = p.match or {}
    doc = {"product_id": f"p-{uuid.uuid4().hex[:8]}", "company_id": cid, "name": p.name,
           "category": p.category, "status": "active",
           "match": {"names": match.get("names") or [p.name], "aliases": match.get("aliases") or [],
                     "exclude": match.get("exclude") or []},
           "competitors": p.competitors or [],
           "created_at": datetime.now(timezone.utc)}
    col("products").insert_one(doc)
    doc["_id"] = str(doc.get("_id", ""))
    return doc


class ProdUpdIn(BaseModel):
    name: str | None = None
    category: str | None = None
    status: str | None = None
    match: dict[str, Any] | None = None
    competitors: list[str] | None = None


@router.put("/{product_id}")
def update_product(product_id: str, p: ProdUpdIn,
                   user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """产品即品牌：更新名称/类目/状态/match（names/aliases/exclude）/competitors。"""
    prod = col("products").find_one({"product_id": product_id})
    if not prod:
        raise HTTPException(status_code=404, detail="产品不存在")
    upd: dict[str, Any] = {}
    for k in ("name", "category", "status", "competitors"):
        v = getattr(p, k)
        if v is not None:
            upd[k] = v
    if p.match is not None:
        base = prod.get("match") or {}
        names = p.match.get("names") if p.match.get("names") is not None else base.get("names")
        aliases = p.match.get("aliases") if "aliases" in p.match else base.get("aliases", [])
        exclude = p.match.get("exclude") if "exclude" in p.match else base.get("exclude", [])
        upd["match"] = {"names": names or [p.name or prod["name"]],
                        "aliases": aliases or [], "exclude": exclude or []}
    if not upd:
        raise HTTPException(status_code=422, detail="无可更新字段")
    col("products").update_one({"product_id": product_id}, {"$set": upd})
    prod.update(upd)
    prod["_id"] = str(prod.get("_id", ""))
    return prod