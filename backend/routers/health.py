"""健康检查路由。"""
from __future__ import annotations

from fastapi import APIRouter, Response

from ..deps import health

router = APIRouter(tags=["health"])


@router.get("/health")
def get_health(response: Response) -> dict:
    """数据库连不上时返回 503，容器健康检查、监控和发版脚本都靠状态码判断。"""
    out = health()
    if not out["mongo"]:
        response.status_code = 503
        out["detail"] = "数据库连不上"
    return out