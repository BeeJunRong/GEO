"""复测/对比路由：触发复测 + 对比列表。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from geo.db import col
from geo.scheduler.retest import run_retest

from ..deps import ADMIN, CLIENT, OPERATOR, check_product, require_role

router = APIRouter(tags=["retest"])


@router.post("/retest")
def post_retest(version: str = "formal", platform: str = "doubao",
                baseline: str = "previous", do_collect: bool = False,
                product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return run_retest(version, platform, baseline=baseline, do_collect=do_collect,
                      product_id=product_id)


@router.get("/comparisons")
def get_comparisons(product_id: str = Query(...),
                    user: dict = Depends(require_role(ADMIN, OPERATOR, CLIENT))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    from geo.utils.soft_delete import live
    cs = list(col("retest_comparisons").find(live(
        {"product_id": {"$in": [product_id, None]}})).sort("created_at", -1))
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.delete("/retest/{comparison_id}")
def delete_comparison(comparison_id: str, user: dict = Depends(require_role(ADMIN))) -> dict:
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("retest_comparisons", {"comparison_id": comparison_id},
                         actor=user, action="delete_comparison", target=comparison_id)
    return {"ok": marked > 0}