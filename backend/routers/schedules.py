"""定时计划：到点自动采集、出日周月报的草稿，或者排几篇新稿。docs/31 §5.1。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.collector.doubao import DEFAULT_REPEATS
from geo.jobs import schedule, store
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/schedules", tags=["schedules"])
_ANY = require_role(ADMIN, OPERATOR, EDITOR)


def _may(kind: str, user: dict) -> None:
    """写稿的计划归能写稿的人，采集和报告的归运营。"""
    if user["role"] not in (ADMIN, EDITOR if kind == "write" else OPERATOR):
        raise HTTPException(status_code=403, detail="无权执行该操作")


@router.get("")
def get_schedules(kind: Literal[schedule.KINDS], product_id: str = Query(...),  # type: ignore[valid-type]
                  user: dict = Depends(_ANY)) -> dict[str, Any]:
    _may(kind, user)
    check_product(product_id, user)
    return {"worker_alive": store.worker_alive(), "plans": schedule.listing(product_id, kind)}


class PlanIn(BaseModel):
    product_id: str
    kind: Literal[schedule.KINDS]  # type: ignore[valid-type]
    every: Literal["day", "week", "month"]
    at_day: int = 0  # 每周是星期几（0 是周一），每月是几号
    hour: int = Field(ge=0, le=23)
    platform: str | None = None
    scope: Literal[store.SCOPES] = "standard"  # type: ignore[valid-type]
    repeats: int = Field(DEFAULT_REPEATS, ge=1, le=10)
    format: str = ""  # 定时写稿：写哪种稿、每次几篇
    count: int = 0


@router.post("")
def post_schedule(p: PlanIn, user: dict = Depends(_ANY)) -> dict[str, Any]:
    _may(p.kind, user)
    check_product(p.product_id, user)
    try:
        return schedule.create(p.product_id, p.model_dump(), user)
    except store.JobError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _plan(schedule_id: str, user: dict) -> dict[str, Any]:
    if not (plan := check_doc("schedules", live({"schedule_id": schedule_id}), user)):
        raise HTTPException(status_code=404, detail="没有这个计划")
    _may(plan["kind"], user)
    return plan


class SwitchIn(BaseModel):
    on: bool


@router.put("/{schedule_id}")
def put_schedule(schedule_id: str, s: SwitchIn, user: dict = Depends(_ANY)) -> dict[str, Any]:
    return schedule.switch(_plan(schedule_id, user), s.on, user)


@router.delete("/{schedule_id}")
def delete_schedule(schedule_id: str, user: dict = Depends(_ANY)) -> dict[str, bool]:
    schedule.remove(_plan(schedule_id, user), user)
    return {"ok": True}
