"""缺口诊断路由：触发诊断 + 缺口列表。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from geo.db import col
from geo.diagnosis.engine import diagnose
from geo.runs.trace import finish_diagnose_run, format_exc, start_diagnose_run

from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(tags=["diagnose"])


@router.post("/diagnose")
def post_diagnose(version: str = "formal", platform: str = "doubao", entity: str = "",
                  product_id: str = "p-huawei-phone",
                  user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    if not entity:  # B3：实体默认取产品名（产品即品牌）
        prod = col("products").find_one({"product_id": product_id})
        entity = (prod or {}).get("name") or "华为手机"
    run = start_diagnose_run(product_id, version, platform, entity)
    try:
        result = diagnose(version, platform, entity, product_id=product_id)
    except Exception as exc:  # noqa: BLE001
        finish_diagnose_run(run["diagnose_run_id"], {}, error=format_exc(exc))
        raise
    finish_diagnose_run(run["diagnose_run_id"], result)
    return {"diagnose_run_id": run["diagnose_run_id"], "diagnose_number": run["diagnose_number"],
            **result}


@router.get("/gaps")
def get_gaps(version: str = "formal", platform: str = "doubao",
             product_id: str = "p-huawei-phone",
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    from geo.utils.soft_delete import live
    gs = list(col("gap_reports").find(live({"question_set_version": version, "platform": platform,
                                            "product_id": product_id})))
    for g in gs:
        g["_id"] = str(g["_id"])
        if g.get("snapshot_id") is not None:
            g["snapshot_id"] = str(g["snapshot_id"])
    return gs