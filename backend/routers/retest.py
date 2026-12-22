"""复测/对比路由：触发复测 + 对比列表。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from geo.db import col
from geo.scheduler.retest import run_retest

router = APIRouter(tags=["retest"])


@router.post("/retest")
def post_retest(version: str = "formal", platform: str = "doubao",
                baseline: str = "previous", do_collect: bool = False,
                product_id: str = "p-huawei-phone") -> dict[str, Any]:
    return run_retest(version, platform, baseline=baseline, do_collect=do_collect,
                      product_id=product_id)


@router.get("/comparisons")
def get_comparisons(product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    cs = list(col("retest_comparisons").find(
        {"product_id": {"$in": [product_id, None]}}).sort("created_at", -1))
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.delete("/{comparison_id}")
def delete_comparison(comparison_id: str) -> dict:
    col("retest_comparisons").delete_one({"comparison_id": comparison_id})
    return {"ok": True}