"""报表路由：列表 / 生成 / 发布给客户 / 下载 HTML 或 PDF。"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from fastapi.responses import FileResponse, Response

from geo.report.exporter import export_jsonl
from geo.utils.product_match import BASELINE_PRODUCT_ID

from .. import services
from ..deps import ADMIN, ALL_ROLES, OPERATOR, check_product, current_user, require_role

router = APIRouter(prefix="/reports", tags=["reports"])


class ReportPublishIn(BaseModel):
    published: bool = True


@router.get("")
def get_reports(product_id: str = Query(...),
                user: dict = Depends(require_role(*ALL_ROLES))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    return services.list_reports(product_id, published_only=user["role"] == "client")


@router.post("")
def post_report(version: str = "formal", platform: str = "doubao", language: str = "zh",
                brand: str | None = None, include_sample: bool = False,
                product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return services.make_report(version, platform=platform, language=language,
                                brand=brand, include_sample=include_sample, product_id=product_id)


@router.post("/{run_id}/publish")
def publish_report(run_id: str, body: ReportPublishIn,
                   user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict:
    from geo.db import col
    from geo.utils.soft_delete import audit, live
    _report_record(run_id, user)
    published_at = datetime.now(timezone.utc) if body.published else None
    col("report_runs").update_one(live({"run_id": run_id}), {"$set": {
        "published": body.published,
        "published_at": published_at,
        "published_by": user.get("username") if body.published else None,
    }})
    audit("report_published" if body.published else "report_unpublished",
          actor=user, target=run_id, detail={"published": body.published})
    return {"run_id": run_id, "published": body.published}


@router.get("/export")
def export_data(version: str = "formal", platform: str = "doubao",
                collect_round: int | None = None, product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> Response:
    """导出当前产品/轮次的原始快照和当前分数，供独立复算。"""
    check_product(product_id, user)
    content, round_no, count = export_jsonl(
        version, platform, product_id=product_id, collect_round=collect_round,
    )
    from geo.utils.soft_delete import audit
    audit("data_exported", actor=user, target=product_id,
          detail={"version": version, "platform": platform, "collect_round": round_no, "rows": count})
    return Response(
        content=content,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": 'attachment; filename="geo-export.jsonl"',
            "X-Export-Count": str(count),
        },
    )


def _report_record(run_id: str, user: dict) -> dict:
    from geo.db import col
    from geo.utils.soft_delete import live
    d = col("report_runs").find_one(live({"run_id": run_id}))
    if not d:
        raise HTTPException(status_code=404, detail="report not found")
    check_product(d.get("product_id") or BASELINE_PRODUCT_ID, user)
    if user["role"] == "client" and not d.get("published"):
        raise HTTPException(status_code=404, detail="report not found")
    return d


def _report_html_path(run_id: str, user: dict) -> Path:
    from geo.report.generator import REPORT_DIR
    d = _report_record(run_id, user)
    if not d.get("html_path"):
        raise HTTPException(status_code=404, detail="report not found")
    p = Path(d["html_path"]).resolve()
    if not p.is_file() or not p.is_relative_to(REPORT_DIR.resolve()):
        raise HTTPException(status_code=404, detail="report file not found")
    return p


def _report_pdf_path(run_id: str, user: dict) -> Path:
    from geo.report.generator import REPORT_DIR
    d = _report_record(run_id, user)
    if not d.get("pdf_path"):
        raise HTTPException(status_code=404, detail="pdf not found")
    p = Path(d["pdf_path"]).resolve()
    if not p.is_file() or not p.is_relative_to(REPORT_DIR.resolve()):
        raise HTTPException(status_code=404, detail="pdf file not found")
    return p


@router.get("/{run_id}/summary")
def get_report_summary(run_id: str, user: dict = Depends(current_user)) -> dict[str, Any]:
    """Return aggregate metrics for the report first screen, without raw answers."""
    d = _report_record(run_id, user)
    from geo.report.generator import collect_run_data, question_counts
    from geo.report.summary import build_summary
    product_id = d.get("product_id") or BASELINE_PRODUCT_ID
    version, platform = d["question_set_version"], d["platform"]
    round_no = d.get("collect_round") or 1
    rows = collect_run_data(
        version, platform, include_sample=bool(d.get("include_sample")),
        product_id=product_id, collect_round=round_no,
    )
    counts = question_counts(version, product_id, rows)
    return build_summary(
        rows, counts, run_id=run_id, product_id=product_id, version=version,
        platform=platform, collect_path=d.get("collect_path") or "c_web", collect_round=round_no,
    )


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


@router.get("/{run_id}/download/pdf")
def download_pdf(run_id: str, user: dict = Depends(current_user)):
    p = _report_pdf_path(run_id, user)
    return FileResponse(p, media_type="application/pdf", filename=p.name)


@router.delete("/{run_id}")
def delete_report(run_id: str, user: dict = Depends(require_role(ADMIN))) -> dict:
    """软删报表记录（文件保留，可恢复 deleted_at）。"""
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("report_runs", {"run_id": run_id}, actor=user,
                         action="delete_report", target=run_id)
    return {"ok": marked > 0}