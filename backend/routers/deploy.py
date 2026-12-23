"""官网部署路由：部署 approved 草稿（DryRun 占位，真实目标待 M4-R1）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from geo.deploy.site import deploy_draft

from ..deps import ADMIN, EDITOR, check_doc, require_role

router = APIRouter(prefix="/deploy", tags=["deploy"])


@router.post("")
def post_deploy(draft_id: str,
                user: dict = Depends(require_role(ADMIN, EDITOR))) -> dict[str, Any]:
    draft = check_doc("content_drafts", {"draft_id": draft_id}, user)
    if not draft:
        raise HTTPException(status_code=404, detail="draft not found")
    try:
        return deploy_draft(draft_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc