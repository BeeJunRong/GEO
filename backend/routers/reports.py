"""报表路由：列表 / 生成 / 下载 HTML。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from geo.utils.product_match import BASELINE_PRODUCT_ID

from .. import services
from ..deps import ADMIN, ALL_ROLES, OPERATOR, check_product, current_user, require_role

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("")
def get_reports(product_id: str = Query(...),
                user: dict = Depends(require_role(*ALL_ROLES))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    return services.list_reports(product_id)


@router.post("")
def post_report(version: str = "formal", platform: str = "doubao", language: str = "zh",
                brand: str | None = None, include_sample: bool = False,
                product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return services.make_report(version, platform=platform, language=language,
                                brand=brand, include_sample=include_sample, product_id=product_id)


def _report_html_path(run_id: str, user: dict) -> Path:
    from geo.db import col
    from geo.report.generator import REPORT_DIR
    from geo.utils.soft_delete import live
    d = col("report_runs").find_one(live({"run_id": run_id}))
    if not d or not d.get("html_path"):
        raise HTTPException(status_code=404, detail="report not found")
    check_product(d.get("product_id") or BASELINE_PRODUCT_ID, user)
    p = Path(d["html_path"]).resolve()
    if not p.is_file() or not p.is_relative_to(REPORT_DIR.resolve()):
        raise HTTPException(status_code=404, detail="report file not found")
    return p


@router.get("/{run_id}/view")
def view_report(run_id: str, user: dict = Depends(current_user)):
    """在线查看：内联返回 HTML（不带 attachment），前端 iframe 嵌入。"""
    from fastapi.responses import HTMLResponse
    p = _report_html_path(run_id, user)
    return HTMLResponse(p.read_text(encoding="utf-8"))


@router.get("/{run_id}/download")
def download_report(run_id: str, user: dict = Depends(current_user)):
    p = _report_html_path(run_id, user)
    return FileResponse(p, media_type="text/html", filename=p.name)


@router.delete("/{run_id}")
def delete_report(run_id: str, user: dict = Depends(require_role(ADMIN))) -> dict:
    """软删报表记录（文件保留，可恢复 deleted_at）。"""
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("report_runs", {"run_id": run_id}, actor=user,
                         action="delete_report", target=run_id)
    return {"ok": marked > 0}