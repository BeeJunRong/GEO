"""报表路由：列表 / 生成 / 下载 HTML。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .. import services

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("")
def get_reports(product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    return [r for r in services.list_reports()
            if r.get("product_id", "p-huawei-phone") == product_id]


@router.post("")
def post_report(version: str = "formal", platform: str = "doubao", language: str = "zh",
                brand: str = "华为手机", include_sample: bool = False,
                product_id: str = "p-huawei-phone") -> dict[str, Any]:
    return services.make_report(version, platform=platform, language=language,
                                brand=brand, include_sample=include_sample, product_id=product_id)


@router.get("/{run_id}/download")
def download_report(run_id: str):
    docs = services.list_reports()
    for d in docs:
        if d.get("run_id") == run_id and d.get("html_path"):
            p = Path(d["html_path"])
            if p.exists():
                return FileResponse(p, media_type="text/html", filename=p.name)
    raise HTTPException(status_code=404, detail="report not found")


@router.delete("/{run_id}")
def delete_report(run_id: str) -> dict:
    from geo.db import col
    rec = col("report_runs").find_one({"run_id": run_id})
    col("report_runs").delete_one({"run_id": run_id})
    if rec:
        for key in ("html_path", "pdf_path"):
            p = rec.get(key)
            if p:
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
    return {"ok": True}