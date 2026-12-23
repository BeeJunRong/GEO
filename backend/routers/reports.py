"""报表路由：列表 / 生成 / 审核 / 下载 HTML。客户只能看到审核通过的客户版。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from geo.collector.platforms import PLATFORMS, platform_label
from geo.db import col
from geo.report.review import CLIENT_REPORT, ReviewConflict, set_review
from geo.utils.product_match import BASELINE_PRODUCT_ID
from geo.utils.soft_delete import audit, live

from .. import services
from ..deps import ADMIN, ALL_ROLES, CLIENT, OPERATOR, check_product, current_user, require_role

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("")
def get_reports(product_id: str = Query(...),
                user: dict = Depends(require_role(*ALL_ROLES))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    if user["role"] != CLIENT:
        return [{**d, "platform_label": platform_label(d.get("platform") or "")}
                for d in services.list_reports(product_id)]
    docs = col("report_runs").find(live({"product_id": product_id, **CLIENT_REPORT})).sort("created_at", -1)
    return [{"run_id": d["run_id"], "platform": d["platform"], "platform_label": platform_label(d["platform"]),
             "collect_round": d["collect_round"], "created_at": str(d["created_at"]), "summary": d["summary"]}
            for d in docs]


@router.post("")
def post_report(version: str = "formal", platform: str = "doubao", language: Literal["zh", "en"] | None = None,
                brand: str | None = None, include_sample: bool = False,
                product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """重新打分并出内部报表，不用重新采集：上次收尾失败，或者打分时模型断开，恢复后用它。

    只排队，马上返回任务；进度看 /runs/current。这个平台已经有一个在打分时返回 409。
    """
    check_product(product_id, user)
    res = services.make_report(version, platform=platform, language=language,
                               brand=brand, include_sample=include_sample, user=user, product_id=product_id)
    audit("create_internal_report", actor=user, target=res["job_id"], detail={"platform": platform})
    return res


@router.post("/client")
def post_client_report(version: str = "formal", platform: str = "doubao", collect_round: int | None = None,
                       product_id: str = Query(...),
                       user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """生成客户版，状态是草稿。collect_round 不填取最新一轮。"""
    from geo.report.client import generate_client_report
    check_product(product_id, user)
    if platform not in PLATFORMS:
        raise HTTPException(status_code=422, detail=f"未知的采集平台：{platform}")
    return generate_client_report(version, platform, product_id=product_id, collect_round=collect_round, actor=user)


class ReviewIn(BaseModel):
    status: Literal["approved", "withdrawn"]
    note: str = ""


def apply_review(collection: str, query: dict[str, str], r: ReviewIn, user: dict, action: str) -> dict[str, Any]:
    """审核通过后客户可见；撤回后立即不可见。复测对比也用它。"""
    try:
        return set_review(collection, query, r.status, actor=user, note=r.note, action=action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="没有这条记录") from exc
    except ReviewConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{run_id}/review")
def post_review(run_id: str, r: ReviewIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    return apply_review("report_runs", {"run_id": run_id}, r, user, "review_report")


def _report_html_path(run_id: str, user: dict) -> Path:
    """客户看不到的（没审核、内部版、别家的）和编号不存在时完全一样，不透露这份报表存在。"""
    from geo.report.generator import REPORT_DIR
    query: dict[str, Any] = {"run_id": run_id}
    if user["role"] == CLIENT:
        query |= {**CLIENT_REPORT, "product_id": {"$in": user.get("products") or []}}
    d = col("report_runs").find_one(live(query))
    if not d or not d.get("html_path"):
        raise HTTPException(status_code=404, detail="没有这份报表")
    check_product(d.get("product_id") or BASELINE_PRODUCT_ID, user)
    p = Path(d["html_path"]).resolve()
    if not p.is_file() or not p.is_relative_to(REPORT_DIR.resolve()):
        raise HTTPException(status_code=404, detail="报表文件找不到了，请重新生成一份")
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