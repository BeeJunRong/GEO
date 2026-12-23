"""导出路由：原始回答 JSONL，供独立复算。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from geo.collector.platforms import PLATFORMS
from geo.export.raw import raw_rows
from geo.utils.soft_delete import audit

from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(prefix="/export", tags=["export"])


@router.get("/raw")
def get_raw(product_id: str = Query(...), version: str = "formal", platform: str = "doubao",
            collect_round: int | None = None, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> Response:
    """一个平台一轮的原始回答。collect_round 不填取最新一轮。"""
    check_product(product_id, user)
    if platform not in PLATFORMS:
        raise HTTPException(status_code=422, detail=f"未知的采集平台：{platform}")
    rows = raw_rows(version, platform, product_id=product_id, collect_round=collect_round)
    if not rows:
        raise HTTPException(status_code=404, detail="没有可导出的回答")
    at = rows[0]["round"]
    audit("export_raw", actor=user, target=product_id,
          detail={"version": version, "platform": platform, "round": at, "rows": len(rows)})
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    return Response(body, media_type="application/x-ndjson", headers={
        "Content-Disposition": f'attachment; filename="raw-{platform}-round{at}.jsonl"'})
