"""官网部署路由：部署 approved 草稿（DryRun 占位，真实目标待 M4-R1）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from geo.deploy.site import deploy_draft
from geo.utils.soft_delete import audit, live

from ..deps import ADMIN, EDITOR, check_doc, require_role

router = APIRouter(prefix="/deploy", tags=["deploy"])


@router.post("")
def post_deploy(draft_id: str,
                user: dict = Depends(require_role(ADMIN, EDITOR))) -> dict[str, Any]:
    if not check_doc("content_drafts", live({"draft_id": draft_id}), user):
        raise HTTPException(status_code=404, detail="草稿不存在或已删除")
    rec = deploy_draft(draft_id)
    if not rec.get("reused"):
        audit("site_deploy_registered", actor=user, target=draft_id, detail={"record_id": rec["record_id"], "url": rec["published_url"]})
    return rec
