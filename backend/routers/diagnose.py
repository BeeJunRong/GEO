"""缺口诊断路由：触发诊断 + 缺口列表。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from geo.db import col
from geo.diagnosis.engine import diagnose

router = APIRouter(tags=["diagnose"])


@router.post("/diagnose")
def post_diagnose(version: str = "v1", platform: str = "doubao", entity: str = "华为手机") -> dict[str, Any]:
    return diagnose(version, platform, entity)


@router.get("/gaps")
def get_gaps(version: str = "v1", platform: str = "doubao",
             product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    gs = list(col("gap_reports").find({"question_set_version": version, "platform": platform,
                                       "product_id": product_id}))
    for g in gs:
        g["_id"] = str(g["_id"])
        if g.get("snapshot_id") is not None:
            g["snapshot_id"] = str(g["snapshot_id"])
    return gs