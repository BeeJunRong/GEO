"""对外接口：别的系统拿钥匙来读数。只有读，没有写。docs/31 §6.4。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from geo.auth import open_keys
from geo.db import col
from geo.publish.records import registered
from geo.report import metrics, period
from geo.utils.product_match import product_name

from ..deps import ADMIN, check_doc, check_product, require_role

router = APIRouter(tags=["open"])


# ---- 管理员建钥匙 ----
@router.get("/open-keys")
def get_keys(product_id: str = Query(...), user: dict = Depends(require_role(ADMIN))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    return open_keys.listing(product_id)


class KeyIn(BaseModel):
    product_id: str
    name: str = Field(min_length=1, max_length=40)


@router.post("/open-keys")
def post_key(k: KeyIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, str]:
    """钥匙只在这里给一次。"""
    check_product(k.product_id, user)
    return open_keys.add(k.product_id, k.name.strip() or "没有名字", user)


@router.post("/open-keys/{key_id}/stop")
def post_key_stop(key_id: str, user: dict = Depends(require_role(ADMIN))) -> dict[str, bool]:
    if not check_doc("open_keys", {"key_id": key_id}, user) or not open_keys.stop(key_id, user):
        raise HTTPException(status_code=404, detail="没有这把钥匙，或者已经停用了")
    return {"ok": True}


# ---- 拿钥匙来读 ----
def brand_of_key(authorization: str = Header("")) -> str:
    try:
        product_id = open_keys.product_of(authorization.removeprefix("Bearer ").strip())
    except open_keys.TooMany as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    if not product_id:
        raise HTTPException(status_code=401, detail="钥匙不对，或者已经停用")
    return product_id


@router.get("/open/v1/visibility")
def open_visibility(product_id: str = Depends(brand_of_key)) -> dict[str, Any]:
    """每家 AI 每一轮提到我们几次。只算不含品牌名的问题。各家的数不要加在一起。"""
    platforms = [{"platform": p["platform"], "name": p["label"], "rounds": [
        {"round": r["collect_round"], "ended_at": str(r["ended_at"]) if r["ended_at"] else None, "mentioned": r["mention"]["k"], "answers": r["mention"]["n"],
         "range_95": r["mention"]["ci"]} for r in p["rounds"]]} for p in metrics.visibility("formal", product_id)["platforms"]]
    return {"brand": product_name(product_id), "platforms": platforms}


@router.get("/open/v1/reports")
def open_reports(product_id: str = Depends(brand_of_key)) -> dict[str, Any]:
    """审核通过的日报、周报、月报。只有标题和一句话，全文要用分享链接。"""
    return {"reports": [{k: r[k] for k in ("run_id", "title", "days", "headline", "created_at")} for r in period.listing({"product_id": product_id, "review.status": "approved"})]}


@router.get("/open/v1/articles")
def open_articles(product_id: str = Depends(brand_of_key)) -> dict[str, Any]:
    """已经发出去的文章。"""
    rows = col("publish_records").find(registered({"product_id": product_id})).sort("published_at", -1).limit(500)
    return {"articles": [{"title": (r.get("content") or {}).get("title") or "", "site": r.get("site"), "url": r.get("published_url"),
                          "published_at": str(r["published_at"]) if r.get("published_at") else None} for r in rows]}
