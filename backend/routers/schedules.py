"""定时计划：到点自动采集，或者出日周月报的草稿。docs/31 §5.1。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.collector.doubao import DEFAULT_REPEATS
from geo.jobs import schedule, store
from geo.utils.soft_delete import live

from ..deps import ADMIN, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/schedules", tags=["schedules"])


@router.get("")
def get_schedules(kind: Literal[schedule.KINDS], product_id: str = Query(...),  # type: ignore[valid-type]
                  user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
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


@router.post("")
def post_schedule(p: PlanIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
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
    return plan


class SwitchIn(BaseModel):
    on: bool


@router.put("/{schedule_id}")
def put_schedule(schedule_id: str, s: SwitchIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    return schedule.switch(_plan(schedule_id, user), s.on, user)


@router.delete("/{schedule_id}")
def delete_schedule(schedule_id: str, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, bool]:
    schedule.remove(_plan(schedule_id, user), user)
    return {"ok": True}
