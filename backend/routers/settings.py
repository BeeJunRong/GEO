"""设置路由：查看 LLM 配置（api_key 掩码）。docs/17 §3。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from geo.config import get_settings

from ..deps import STAFF, require_role

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/llm")
def get_llm(user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    s = get_settings()
    key = s.llm_api_key or ""
    masked = (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("*" * len(key) if key else "")
    return {"base_url": s.llm_base_url, "model": s.llm_model, "api_key_masked": masked}