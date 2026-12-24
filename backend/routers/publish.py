"""发布到客户账号、投放登记（docs/29）。

账号由运营管，发布由编辑做，客户看不到。没有点赞、收藏的接口，不要加；回复评论在 replies.py。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.db import col
from geo.jobs import store
from geo.publish import accounts, records, tasks
from geo.utils.product_match import own
from geo.utils.soft_delete import audit, live, soft_delete

from ..deps import ADMIN, EDITOR, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/publish", tags=["publish"])
_PUB = require_role(ADMIN, EDITOR)
_ACCOUNTS = require_role(ADMIN, OPERATOR)
_SEE = require_role(ADMIN, OPERATOR, EDITOR)


class Consent(BaseModel):
    agreed_by: str = Field(max_length=100)
    agreed_on: date
    note: str = Field(max_length=500)


class NewAccount(BaseModel):
    product_id: str
    platform: str
    name: str = Field(min_length=1, max_length=50)
    per_day: int = Field(ge=1, le=50)
    gap_minutes: int = Field(ge=1, le=7 * 24 * 60)
    origin_url: str = Field("", max_length=2000)


class AccountChange(BaseModel):
    """只改填了的几项。"""
    name: str | None = Field(None, min_length=1, max_length=50)
    per_day: int | None = Field(None, ge=1, le=50)
    gap_minutes: int | None = Field(None, ge=1, le=7 * 24 * 60)
    origin_url: str | None = Field(None, max_length=2000)
    auto: bool | None = None
    consent: Consent | None = None


class AccountState(BaseModel):
    enabled: bool
    reason: str = Field("", max_length=500)


class Info(BaseModel):
    """广告和 AI 标识。is_ad、ai_used 没有默认值，一定要人选。"""
    rev: int
    is_ad: bool
    ai_used: bool
    ai_label: Literal["text", "platform", "both"] | None = None
    cover_url: str = Field("", max_length=2000)


class NewTask(BaseModel):
    draft_id: str
    rev: int
    account_id: str
    not_before: date | None = None  # 这一天起才发


class Schedule(BaseModel):
    not_before: date | None = None


class Result(BaseModel):
    result: Literal["published", "not_sent", "rejected", "cancelled"]
    url: str = Field("", max_length=2000)
    note: str = Field("", max_length=500)


class PubIn(BaseModel):
    draft_id: str
    channel: str
    published_url: str
    owner: str


def _found(collection: str, query: dict[str, Any], user: dict, name: str) -> dict[str, Any]:
    doc = check_doc(collection, live(query), user)
    if not doc:
        raise HTTPException(status_code=404, detail=f"{name}不存在或已删除")
    return doc


def _account(account_id: str, user: dict) -> dict[str, Any]:
    return _found("channel_accounts", {"account_id": account_id}, user, "账号")


def _draft(draft_id: str, user: dict) -> dict[str, Any]:
    return _found("content_drafts", {"draft_id": draft_id}, user, "草稿")


@router.get("/board")
def get_board(product_id: str = Query(...), user: dict = Depends(_SEE)) -> dict[str, Any]:
    check_product(product_id, user)
    return {**tasks.board(own(product_id)), "worker_alive": store.worker_alive()}


@router.post("/accounts")
def post_account(a: NewAccount, user: dict = Depends(_ACCOUNTS)) -> dict[str, Any]:
    check_product(a.product_id, user)
    made = accounts.create(a.product_id, a.platform, {"name": a.name.strip(), "per_day": a.per_day, "gap_minutes": a.gap_minutes,
                                                      "origin_url": a.origin_url.strip()}, user)
    return {"account_id": made["account_id"]}


@router.put("/accounts/{account_id}")
def put_account(account_id: str, a: AccountChange, user: dict = Depends(_ACCOUNTS)) -> dict[str, Any]:
    new = {k: v.strip() if isinstance(v, str) else v for k, v in a.model_dump(exclude_none=True).items()}
    accounts.update(_account(account_id, user), new, user)
    return {"ok": True}


@router.post("/accounts/{account_id}/state")
def post_account_state(account_id: str, s: AccountState, user: dict = Depends(_ACCOUNTS)) -> dict[str, Any]:
    accounts.set_enabled(_account(account_id, user), s.enabled, s.reason, user)
    return {"enabled": s.enabled}


@router.put("/drafts/{draft_id}/info")
def put_info(draft_id: str, i: Info, user: dict = Depends(_PUB)) -> dict[str, Any]:
    return tasks.save_info(_draft(draft_id, user), i.rev, {**i.model_dump(exclude={"rev"}), "cover_url": i.cover_url.strip()}, user)


@router.post("/tasks")
def post_task(t: NewTask, user: dict = Depends(_PUB)) -> dict[str, Any]:
    task = tasks.create(_draft(t.draft_id, user), t.rev, _account(t.account_id, user), user, t.not_before)
    return {"task_id": task["task_id"]}


@router.put("/tasks/{task_id}/schedule")
def put_schedule(task_id: str, s: Schedule, user: dict = Depends(_PUB)) -> dict[str, Any]:
    """改成哪天发。不填就是马上可以发。"""
    tasks.reschedule(_found("publish_tasks", {"task_id": task_id}, user, "发布任务"), s.not_before, user)
    return {"ok": True}


@router.get("/tasks/{task_id}/package")
def get_package(task_id: str, user: dict = Depends(_PUB)) -> dict[str, Any]:
    task = _found("publish_tasks", {"task_id": task_id}, user, "发布任务")
    return tasks.package(task, accounts.find(task["account_id"]))


@router.post("/tasks/{task_id}/result")
def post_result(task_id: str, r: Result, user: dict = Depends(_PUB)) -> dict[str, Any]:
    tasks.set_result(_found("publish_tasks", {"task_id": task_id}, user, "发布任务"), r.result, r.url, r.note, user)
    return {"ok": True}


# ---- 投放登记 ----

@router.post("")
def post_publish(p: PubIn, user: dict = Depends(_PUB)) -> dict[str, Any]:
    _draft(p.draft_id, user)
    rec = records.register_publish(p.draft_id, p.channel, p.published_url, p.owner)
    audit("publish_registered", actor=user, target=p.draft_id, detail={"record_id": rec["record_id"], "url": p.published_url})
    return rec


@router.delete("/{record_id}")
def delete_publish(record_id: str, product_id: str = Query(...),
                   user: dict = Depends(_PUB)) -> dict:
    check_product(product_id, user)
    marked = soft_delete("publish_records", {"record_id": record_id, "product_id": own(product_id)},
                         actor=user, action="delete_publish", target=record_id)
    return {"ok": marked > 0}


@router.get("")
def list_publish(product_id: str = Query(...),
                 user: dict = Depends(_PUB)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    return list(col("publish_records").find(records.registered({"product_id": own(product_id)}), {"_id": 0, "content": 0, "reviews": 0})
                .sort("published_at", -1))
