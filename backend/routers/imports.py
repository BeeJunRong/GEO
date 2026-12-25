"""手动导入回答路由：下载表格、上传、在页面上填、确认导入。docs/27 §8。"""
from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from geo.collector import manual
from geo.collector.platforms import BY_HAND, DEFAULT_REPEATS, platform_label

from .. import services
from ..deps import ADMIN, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/imports", tags=["imports"])

_EDIT = require_role(ADMIN, OPERATOR)
Platform = Literal[BY_HAND]  # type: ignore[valid-type]  # 网页问来的回答不能记到官方 API 名下
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/template")
def get_template(platform: Platform, version: str = "formal", repeats: int = Query(DEFAULT_REPEATS, ge=1, le=manual.MAX_REPEATS),
                 product_id: str = Query(...), user: dict = Depends(_EDIT)) -> Response:
    check_product(product_id, user)
    name = quote(f"{platform_label(platform)}-每题{repeats}次.xlsx")
    return Response(manual.template(version, platform, repeats, product_id=product_id), media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


@router.get("/draft")
def get_draft(platform: Platform, version: str = "formal", repeats: int = Query(DEFAULT_REPEATS, ge=1, le=manual.MAX_REPEATS),
              product_id: str = Query(...), user: dict = Depends(_EDIT)) -> dict[str, Any]:
    """自己的草稿和检查结果。没有草稿时按 repeats 给一份空的。"""
    check_product(product_id, user)
    return manual.draft(version, platform, repeats, product_id=product_id, user=user)


class RowIn(BaseModel):
    key: str | None = None  # 改表格里的行时带上，知道改的是哪一行
    question_id: str
    repeat: int = Field(ge=0, le=999)
    text: str
    urls: str = ""
    no_urls: Literal["", "none", "unknown"] = ""
    asked_at: str = ""
    asked_by: str = Field("", max_length=50)


class DraftIn(BaseModel):
    product_id: str
    platform: Platform
    version: str = "formal"
    repeats: int = Field(ge=1, le=manual.MAX_REPEATS)
    rows: list[RowIn] = []
    drop: list[str] = []


@router.put("/draft")
def put_draft(d: DraftIn, user: dict = Depends(_EDIT)) -> dict[str, Any]:
    """存几行、去掉几行，返回整份的检查结果。"""
    check_product(d.product_id, user)
    return manual.save(d.version, d.platform, d.repeats, [r.model_dump() for r in d.rows], d.drop, product_id=d.product_id, user=user)


@router.post("/file")
def post_file(file: UploadFile, platform: Platform, version: str = "formal", product_id: str = Query(...),
              user: dict = Depends(_EDIT)) -> dict[str, Any]:
    """传填好的表格，换掉原来的草稿。只检查，不入库。"""
    check_product(product_id, user)
    return manual.upload(version, platform, file.filename or "", file.file.read(manual.MAX_FILE + 1), product_id=product_id, user=user)


@router.post("/{import_id}/confirm")
def post_confirm(import_id: str, rev: int = Query(...), product_id: str = Query(...), user: dict = Depends(_EDIT)) -> dict[str, Any]:
    """确认导入。rev 是看过的那一版，之后改过的要重新看。"""
    check_product(product_id, user)
    job = check_doc("collect_jobs", {"job_id": import_id, "manual": True}, user)
    if not job:
        raise HTTPException(status_code=404, detail="没有这份草稿，或者已经过期")
    if job["drafted_by"] != user["username"]:
        raise HTTPException(status_code=403, detail="这份草稿是别人填的，请让他来确认")
    return services.job_view(manual.confirm(job, rev, user))
