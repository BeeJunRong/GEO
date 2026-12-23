"""去哪发路由：每家 AI 引用了哪些网站和文章；增改网站资料。docs/08 §2.2。"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.publish import sites
from geo.report.where import where_to_publish

from ..deps import ADMIN, EDITOR, OPERATOR, check_product, require_role

router = APIRouter(prefix="/where", tags=["where"])

_EDIT = require_role(ADMIN, OPERATOR)


@router.get("")
def get_where(version: str = "formal", product_id: str = Query(...),
              user: dict = Depends(require_role(ADMIN, OPERATOR, EDITOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return where_to_publish(version, product_id=product_id)


class SiteIn(BaseModel):
    name: str
    domains: list[str]
    publish: Literal[sites.PUBLISH] = "unknown"
    how: str = ""
    formats: list[Literal[sites.FORMATS]] = []
    ad_label: str = ""
    rule_url: str = ""
    rule_checked_on: date | None = None
    owner: str = ""


class SiteEdit(SiteIn):
    rev: int  # 看到的是第几版


def _save(s: SiteIn, user: dict[str, Any], site_id: str | None = None, rev: int = 0) -> dict[str, Any]:
    """网站资料所有品牌共用，所以不带 product_id。"""
    try:
        saved = sites.save(s.model_dump(mode="json", exclude={"rev"}), user, site_id, rev)
    except sites.SiteConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not saved:
        raise HTTPException(status_code=404, detail="这个网站还没有登记")
    return saved


@router.post("/sites")
def post_site(s: SiteIn, user: dict = Depends(_EDIT)) -> dict[str, Any]:
    return _save(s, user)


@router.put("/sites/{site_id}")
def put_site(site_id: str, s: SiteEdit, user: dict = Depends(_EDIT)) -> dict[str, Any]:
    return _save(s, user, site_id, s.rev)
