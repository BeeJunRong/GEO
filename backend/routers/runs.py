"""评测运行路由。触发=调用固定 DAG（非 Agent）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .. import services
from ..deps import db

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("")
def post_run(version: str = "v1", platform: str = "doubao", brand: str = "华为手机",
             product_id: str = "p-huawei-phone") -> dict[str, Any]:
    return services.trigger_run(version, platform=platform, brand=brand, product_id=product_id)


@router.get("")
def get_runs() -> list[dict[str, Any]]:
    # 运行历史以 report_runs 近似（首期）
    return services.list_reports()