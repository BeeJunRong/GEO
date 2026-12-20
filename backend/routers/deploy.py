"""官网部署路由：部署 approved 草稿（DryRun 占位，真实目标待 M4-R1）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from geo.deploy.site import deploy_draft

router = APIRouter(prefix="/deploy", tags=["deploy"])


@router.post("")
def post_deploy(draft_id: str) -> dict[str, Any]:
    return deploy_draft(draft_id)