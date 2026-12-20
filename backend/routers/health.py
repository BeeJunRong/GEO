"""健康检查路由。"""
from __future__ import annotations

from fastapi import APIRouter

from ..deps import health

router = APIRouter(tags=["health"])


@router.get("/health")
def get_health() -> dict:
    return health()