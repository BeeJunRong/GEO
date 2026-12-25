"""官网检查和爬虫来访。docs/31 §6.1、§6.2。"""
from __future__ import annotations

import io
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from geo.deploy import check, make, visits
from geo.report.rivals import config

from ..deps import ADMIN, EDITOR, OPERATOR, check_product, require_role

router = APIRouter(prefix="/site", tags=["site"])
_WHO = require_role(ADMIN, OPERATOR, EDITOR)


@router.get("")
def get_site(product_id: str = Query(...), user: dict = Depends(_WHO)) -> dict[str, Any]:
    check_product(product_id, user)
    return {"domains": config(product_id)["domains"], "check": check.latest(product_id), "visits": visits.latest(product_id)}


class CheckIn(BaseModel):
    product_id: str
    domain: str


@router.post("/check")
def post_check(c: CheckIn, user: dict = Depends(_WHO)) -> dict[str, Any]:
    check_product(c.product_id, user)
    try:
        return check.check(c.product_id, c.domain, user)
    except check.TooSoon as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/files")
def get_files(product_id: str = Query(...), domain: str = Query(...), user: dict = Depends(_WHO)) -> dict[str, Any]:
    """站点地图、结构化数据、llms.txt。现做现给，不存。"""
    check_product(product_id, user)
    try:
        return {"files": make.files(product_id, domain)}
    except make.NotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/visits")
def post_visits(file: UploadFile = File(...), product_id: str = Query(...), user: dict = Depends(_WHO)) -> dict[str, Any]:
    """传访问日志。只数数，日志本身不存。"""
    check_product(product_id, user)
    try:
        return visits.save(product_id, io.TextIOWrapper(file.file, encoding="utf-8", errors="replace"), user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
