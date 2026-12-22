"""评测运行路由。触发=调用固定 DAG（非 Agent）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from geo.db import col

from .. import services
from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("")
def post_run(version: str = "formal", platform: str = "doubao", brand: str | None = None,
             scope: str = "standard", collect_round: int = 1, headless: bool = False,
             product_id: str = "p-huawei-phone",
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return services.trigger_run(version, platform=platform, brand=brand, product_id=product_id,
                                scope=scope, collect_round=collect_round, headless=headless)


@router.get("")
def get_runs(product_id: str = "p-huawei-phone",
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    rs = list(col("eval_runs").find({"product_id": product_id}).sort("started_at", -1).limit(50))
    for r in rs:
        r["_id"] = str(r["_id"])
        for k in ("started_at", "ended_at"):
            if r.get(k):
                r[k] = str(r[k])
    return rs