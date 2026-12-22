"""评测运行路由。触发=调用固定 DAG（非 Agent）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from geo.db import col

from .. import services

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("")
def post_run(version: str = "formal", platform: str = "doubao", brand: str = "华为手机",
             product_id: str = "p-huawei-phone") -> dict[str, Any]:
    return services.trigger_run(version, platform=platform, brand=brand, product_id=product_id)


@router.get("")
def get_runs(product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    rs = list(col("eval_runs").find({"product_id": product_id}).sort("started_at", -1).limit(50))
    for r in rs:
        r["_id"] = str(r["_id"])
        for k in ("started_at", "ended_at"):
            if r.get(k):
                r[k] = str(r[k])
    return rs