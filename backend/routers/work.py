"""今天做什么：任务和排期、选题矩阵、开局引导。docs/31 §3。"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.utils.soft_delete import live
from geo.work import assistant, evidence, setup, tasks, topics

from ..deps import ADMIN, EDITOR, OPERATOR, STAFF, check_doc, check_product, require_role

router = APIRouter(tags=["work"])
_MANAGE = (ADMIN, OPERATOR, EDITOR)  # 能安排任务的；别的同事只能改分给自己的


class NewTask(BaseModel):
    product_id: str
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["fact", "write", "page", "publish", "collect", "other"] = "other"
    question_id: str | None = None
    assignee: str | None = None
    due: date | None = None
    note: str = Field("", max_length=1000)
    gap_id: str | None = None  # 从哪条缺口、哪次专项诊断来的，记在任务上当依据
    special_id: str | None = None


class TaskChange(BaseModel):
    """只改填了的几项。"""
    title: str | None = Field(None, min_length=1, max_length=200)
    kind: Literal["fact", "write", "page", "publish", "collect", "other"] | None = None
    assignee: str | None = None
    due: date | None = None
    note: str | None = Field(None, max_length=1000)
    status: Literal["todo", "doing", "done", "dropped"] | None = None


@router.get("/tasks")
def get_tasks(product_id: str = Query(...), user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return tasks.board(product_id)


@router.post("/tasks")
def post_task(t: NewTask, user: dict = Depends(require_role(*_MANAGE))) -> dict[str, Any]:
    check_product(t.product_id, user)
    try:
        why = evidence.collect(t.product_id, t.question_id, gap_id=t.gap_id, special_id=t.special_id)
        return tasks.create(t.product_id, t.model_dump(mode="json", exclude={"product_id", "gap_id", "special_id"}), user, why)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/tasks/{work_id}")
def put_task(work_id: str, t: TaskChange, user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    doc = check_doc("tasks", live({"task_id": work_id}), user)
    if not doc:
        raise HTTPException(status_code=404, detail="没有这个任务，可能已经删了")
    new = t.model_dump(mode="json", exclude_unset=True)
    if any(k in new and not new[k] for k in ("title", "kind", "status")):
        raise HTTPException(status_code=422, detail="要做什么、哪一类、到哪一步都不能空")
    try:
        return tasks.change(doc, new, user, manager=user["role"] in _MANAGE)
    except tasks.NotYours as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/topics")
def get_topics(version: str = "formal", product_id: str = Query(...), user: dict = Depends(require_role(*_MANAGE))) -> dict[str, Any]:
    check_product(product_id, user)
    return topics.matrix(version, product_id)


@router.get("/setup")
def get_setup(product_id: str = Query(...), user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return {"steps": setup.steps(product_id)}


class Asked(BaseModel):
    product_id: str
    question: str = Field(min_length=1, max_length=assistant.ASK_MAX)


@router.post("/assistant")
def post_assistant(a: Asked, user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    """只查，不写数据，也不记问了什么。"""
    check_product(a.product_id, user)
    return assistant.answer(a.question, a.product_id, user)
