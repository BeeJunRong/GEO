"""公司/产品路由（docs/19）：列表 + 新建。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from geo.db import col
from geo.utils.soft_delete import audit, live
from geo.utils.trash import PRODUCT_CASCADE

from ..deps import ADMIN, current_user, require_role

router = APIRouter(prefix="/products", tags=["products"])


@router.get("")
def list_products(user: dict = Depends(current_user)) -> list[dict[str, Any]]:
    ps = list(col("products").find(live({})))
    comps = {c["company_id"]: c for c in col("companies").find()}
    for p in ps:
        p["_id"] = str(p["_id"])
        p["company_name"] = comps.get(p.get("company_id"), {}).get("name")
    if user["role"] != ADMIN:  # 非 admin 只见授权产品
        ps = [p for p in ps if p["product_id"] in (user.get("products") or [])]
    return ps


@router.get("/companies")
def list_companies(user: dict = Depends(require_role(ADMIN))) -> list[dict[str, Any]]:
    cs = list(col("companies").find())
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.delete("/{product_id}")
def delete_product(product_id: str, confirm: bool = False,
                   user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """软删产品 + 级联软删业务数据（可恢复 deleted_at）。confirm=true 才物理清除。"""
    from geo.utils.soft_delete import purge, soft_delete_many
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
    category: str = "其他"
    match: dict[str, Any] | None = None


@router.post("")
def create_product(p: ProdIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    cid = p.company_id
    if not cid:
        c = col("companies").find_one() or {}
        cid = c.get("company_id")  # 未填公司名则留空，PUT /settings/company 时回填
    match = p.match or {}
    doc = {"product_id": f"p-{uuid.uuid4().hex[:8]}", "company_id": cid, "name": p.name,
           "category": p.category, "status": "active",
           "match": {"names": match.get("names") or [p.name], "aliases": match.get("aliases") or [],
                     "exclude": match.get("exclude") or []},
           "created_at": datetime.now(timezone.utc)}
    col("products").insert_one(doc)
    doc["_id"] = str(doc.get("_id", ""))
    return doc


def _relabel_questions(product_id: str) -> None:
    """品牌写法改了，重算每题是否含品牌名（报表按它分组）。人工标注的基线题集不动。"""
    from geo.utils.product_match import brand_config, find_mentions
    words, exclude = brand_config(product_id)
    for q in col("questions").find({"product_id": product_id, "brand_baseline": None}):
        has = bool(find_mentions(q.get("text"), words, exclude))
        if has != bool(q.get("contains_brand_word")):
            col("questions").update_one({"_id": q["_id"]}, {"$set": {"contains_brand_word": has}})


class ProdUpdIn(BaseModel):
    name: str | None = None
    category: str | None = None
    status: str | None = None
    match: dict[str, Any] | None = None


@router.put("/{product_id}")
def update_product(product_id: str, p: ProdUpdIn,
                   user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """产品即品牌：更新名称/类目/状态/match（names/aliases/exclude）。其它品牌由 LLM 抽取，不设监视名单。"""
    prod = col("products").find_one(live({"product_id": product_id}))
    if not prod:
        raise HTTPException(status_code=404, detail="产品不存在")
    upd: dict[str, Any] = {}
    for k in ("name", "category", "status"):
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
    if "match" in upd or "name" in upd:
        _relabel_questions(product_id)
    audit("update_product", actor=user, target=product_id, detail=upd)
    prod["_id"] = str(prod.get("_id", ""))
    return prod