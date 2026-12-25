"""浏览器助手（docs/29 §13）。/helpers 给登录的人管钥匙，/helper 给扩展用，两边的凭据不通用。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field

from geo.auth import helpers
from geo.db import col
from geo.publish import accounts, tasks
from geo.publish.platforms import PLATFORMS
from geo.utils.product_match import own
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, check_doc, require_role

router = APIRouter(tags=["helper"])
_PUB = require_role(ADMIN, EDITOR)


class NewHelper(BaseModel):
    name: str = Field(min_length=1, max_length=40, pattern=r"\S")


@router.get("/helpers")
def get_helpers(user: dict = Depends(_PUB)) -> list[dict[str, Any]]:
    return helpers.listing(user)


@router.post("/helpers")
def post_helper(h: NewHelper, user: dict = Depends(_PUB)) -> dict[str, str]:
    """钥匙只在这里给一次。"""
    return helpers.add(h.name.strip(), user)


@router.post("/helpers/{helper_id}/stop")
def post_helper_stop(helper_id: str, user: dict = Depends(_PUB)) -> dict[str, bool]:
    if not helpers.stop(helper_id, user):
        raise HTTPException(status_code=404, detail="没有这个助手，或者已经停用了")
    return {"ok": True}


@router.get("/helpers/extension.zip")
def get_extension(_: dict = Depends(_PUB)) -> Response:
    return Response(helpers.package(), media_type="application/zip", headers={"Content-Disposition": "attachment; filename=geo-browser-helper.zip"})


# ---- 扩展用的 ----

def person(authorization: str = Header("")) -> dict[str, Any]:
    user = helpers.user_of(authorization.removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="钥匙不对、过期或停用了，到「优化 › 发布」重新连接")
    return user


def _task(task_id: str, user: dict[str, Any]) -> dict[str, Any]:
    task = check_doc("publish_tasks", live({"task_id": task_id}), user)
    if not task or PLATFORMS[task["platform"]].way != "manual":
        raise HTTPException(status_code=404, detail="没有这条要人发的稿")
    return task


@router.get("/helper/tasks")
def get_tasks(user: dict = Depends(person)) -> dict[str, Any]:
    """现在该由人发的稿。排在以后的日子的不列。"""
    mine = {} if user["role"] == ADMIN else {"product_id": {"$in": user["products"]}}
    rows = []
    for p in col("products").find(live(mine)).sort("name", 1):
        for t in col("publish_tasks").find(live({"product_id": own(p["product_id"]), "status": "waiting"})).sort("created_at", 1):
            platform = PLATFORMS[t["platform"]]
            if platform.way == "manual" and not tasks.not_today(t):
                acc = accounts.find(t["account_id"])
                rows.append({"task_id": t["task_id"], "title": t["content"]["title"], "brand": p["name"], "platform_label": platform.label,
                             "account": (acc or {}).get("name"), "wait": tasks.holding(t, acc)[1]})
    return {"user": user["username"], "tasks": rows}


@router.get("/helper/tasks/{task_id}")
def get_task(task_id: str, user: dict = Depends(person)) -> dict[str, Any]:
    task = _task(task_id, user)
    platform = PLATFORMS[task["platform"]]
    return {**tasks.package(task, accounts.find(task["account_id"])), "task_id": task_id, "platform_label": platform.label,
            "editor_url": platform.editor_url, "hosts": platform.hosts}


class Sent(BaseModel):
    url: str = Field(max_length=2000)


@router.post("/helper/tasks/{task_id}/published")
def post_published(task_id: str, s: Sent, user: dict = Depends(person)) -> dict[str, bool]:
    task = _task(task_id, user)
    if task["status"] != "waiting":  # 改网址到页面上改
        raise HTTPException(status_code=409, detail=f"这篇现在是「{tasks.STATUS[task['status']]}」，到「优化 › 发布」里改")
    if why := PLATFORMS[task["platform"]].not_article(s.url.strip()):
        raise HTTPException(status_code=422, detail=why)
    tasks.set_result(task, "published", s.url, "", user)
    return {"ok": True}
