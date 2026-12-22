"""回收站路由：查看已删数据并恢复。删除多数限管理员，恢复统一限管理员。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.utils.trash import RestoreConflict, list_trash, restore

from ..deps import ADMIN, require_role

router = APIRouter(prefix="/trash", tags=["trash"])


class RestoreIn(BaseModel):
    kind: str
    id: str
    product_id: str = ""  # 恢复产品时不需要


@router.get("")
def get_trash(product_id: str = Query(...),
              user: dict = Depends(require_role(ADMIN))) -> list[dict[str, Any]]:
    return list_trash(product_id)


@router.post("/restore")
def post_restore(r: RestoreIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    try:
        return {"ok": True, "restored": restore(r.kind, r.id, r.product_id, actor=user)}
    except RestoreConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="回收站里没有这条数据") from exc
