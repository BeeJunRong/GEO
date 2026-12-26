"""图片库（docs/08 §12）：上传、改说明、删除、看图。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from geo.content import pictures
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, OPERATOR, STAFF, check_doc, check_product, require_role

router = APIRouter(prefix="/pictures", tags=["pictures"])

_VIEW = require_role(*STAFF)
_EDIT = require_role(ADMIN, OPERATOR, EDITOR)


def _picture(picture_id: str, user: dict) -> dict[str, Any]:
    pic = check_doc(pictures.POOL, live({"picture_id": picture_id}), user)
    if not pic:
        raise HTTPException(status_code=404, detail="图片不存在或已删除")
    return pic


@router.get("")
def get_pictures(product_id: str = Query(...), user: dict = Depends(_VIEW)) -> dict[str, Any]:
    check_product(product_id, user)
    return {"rows": pictures.board(product_id), "most": pictures.MAX_PICTURES, "per_article": pictures.PER_ARTICLE}


@router.post("")
def post_picture(file: UploadFile = File(...), note: str = Form(""), product_id: str = Query(...), user: dict = Depends(_EDIT)) -> dict[str, str]:
    check_product(product_id, user)
    return {"picture_id": pictures.add(product_id, file.file.read(pictures.MAX_UPLOAD + 1), note, user)["picture_id"]}


class NoteIn(BaseModel):
    note: str


@router.patch("/{picture_id}")
def patch_picture(picture_id: str, n: NoteIn, user: dict = Depends(_EDIT)) -> dict[str, bool]:
    pictures.update(_picture(picture_id, user), n.note, user)
    return {"ok": True}


@router.delete("/{picture_id}")
def delete_picture(picture_id: str, user: dict = Depends(_EDIT)) -> dict[str, bool]:
    pictures.remove(_picture(picture_id, user), user)
    return {"ok": True}


@router.get("/{picture_id}/file")
def get_file(picture_id: str, user: dict = Depends(_VIEW)) -> Response:
    pic = _picture(picture_id, user)
    return Response(bytes(pic["data"]), media_type=pic["kind"], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
