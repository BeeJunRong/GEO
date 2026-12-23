"""评论：收进来、分类、一条一条地回（docs/30）。

只回自己内容下面的。没有主动去别处评论、全部发送、点赞、隐藏或删除评论的接口，不要加。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.jobs import store
from geo.publish import accounts
from geo.replies import answers, auto, inbox, sender
from geo.replies.kinds import ANSWERABLE, KINDS
from geo.utils.product_match import own
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, FACT_REVIEWER, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/replies", tags=["replies"])
_WORK = require_role(ADMIN, OPERATOR, EDITOR)  # 看评论、回评论
_ACCOUNTS = require_role(ADMIN, OPERATOR)      # 读留言、自动发送、次数
_WRITE = require_role(ADMIN, EDITOR)           # 写标准答案
_ANSWERS = require_role(ADMIN, OPERATOR, EDITOR, FACT_REVIEWER)
_REVIEWERS = {"editor": (ADMIN, EDITOR), "fact": (ADMIN, FACT_REVIEWER)}


class Pasted(BaseModel):
    account_id: str
    title: str
    url: str = Field("", max_length=2000)
    texts: list[str]


class Text(BaseModel):
    no: int  # 看的是第几次写的
    text: str = Field(max_length=1000)


class Send(BaseModel):
    no: int


class Result(BaseModel):
    result: Literal["replied", "not_sent", "ignored", "human", "again", "closed", "wrong"]
    note: str = Field("", max_length=500)


class Answer(BaseModel):
    type: str
    question: str = Field(max_length=200)
    about: str = Field("", max_length=100)
    text: str = Field(max_length=1000)
    used_fact_ids: list[str]
    valid_from: str
    valid_to: str


class NewAnswer(Answer):
    product_id: str


class AnswerChange(Answer):
    rev: int


class Review(BaseModel):
    kind: Literal["editor", "fact"]
    ok: bool
    rev: int
    note: str = Field("", max_length=500)


class Reason(BaseModel):
    reason: str = Field(max_length=500)


class Settings(BaseModel):
    read: bool | None = None
    limits: dict[str, Any] | None = None


class Switch(BaseModel):
    on: bool
    permit: str = Field("", max_length=1000)
    operator: str = Field("", max_length=100)
    reason: str = Field("", max_length=500)


def _found(name: str, key: str, value: str, user: dict, label: str) -> dict[str, Any]:
    doc = check_doc(name, live({key: value}), user)
    if not doc:
        raise HTTPException(status_code=404, detail=f"{label}不存在或已删除")
    return doc


def _comment(comment_id: str, user: dict) -> dict[str, Any]:
    return _found("comments", "comment_id", comment_id, user, "评论")


def _account(account_id: str, user: dict) -> dict[str, Any]:
    return _found("channel_accounts", "account_id", account_id, user, "账号")


def _answer(answer_id: str, user: dict) -> dict[str, Any]:
    return _found("reply_answers", "answer_id", answer_id, user, "标准答案")


@router.get("/board")
def get_board(product_id: str = Query(...), tab: Literal["now", "wait", "done"] = "now", user: dict = Depends(_WORK)) -> dict[str, Any]:
    check_product(product_id, user)
    return {**inbox.board(own(product_id), tab), "worker_alive": store.worker_alive()}


@router.post("/paste")
def post_paste(p: Pasted, user: dict = Depends(_WORK)) -> dict[str, int]:
    return inbox.paste(_account(p.account_id, user), p.title, p.url, p.texts, user)


@router.get("/items/{comment_id}/text")
def get_text(comment_id: str, user: dict = Depends(_WORK)) -> dict[str, Any]:
    """取回复去复制。取之前再查一遍答案和事实。"""
    c = _comment(comment_id, user)
    inbox.check_ready(c, accounts.find(c["account_id"]))
    return {"text": c["reply"]["text"], "no": c["reply"]["no"]}


@router.put("/items/{comment_id}/text")
def put_text(comment_id: str, t: Text, user: dict = Depends(_WORK)) -> dict[str, int]:
    return {"no": inbox.edit(_comment(comment_id, user), t.no, t.text, user)}


@router.post("/items/{comment_id}/send")
def post_send(comment_id: str, s: Send, user: dict = Depends(_WORK)) -> dict[str, str]:
    c = _comment(comment_id, user)
    return {"status": sender.send_by_person(c, accounts.find(c["account_id"]), s.no, user)}


@router.post("/items/{comment_id}/result")
def post_result(comment_id: str, r: Result, user: dict = Depends(_WORK)) -> dict[str, bool]:
    inbox.set_result(_comment(comment_id, user), r.result, r.note, user)
    return {"ok": True}


# ---- 标准答案 ----

@router.get("/answers")
def get_answers(product_id: str = Query(...), user: dict = Depends(_ANSWERS)) -> dict[str, Any]:
    check_product(product_id, user)
    return {"answers": answers.listed(product_id), "types": [{"key": k, "label": KINDS[k].label} for k in ANSWERABLE]}


@router.post("/answers")
def post_answer(a: NewAnswer, user: dict = Depends(_WRITE)) -> dict[str, str]:
    check_product(a.product_id, user)
    return {"answer_id": answers.create(a.product_id, a.model_dump(exclude={"product_id"}), user)["answer_id"]}


@router.put("/answers/{answer_id}")
def put_answer(answer_id: str, a: AnswerChange, user: dict = Depends(_WRITE)) -> dict[str, int]:
    return {"rev": answers.edit(_answer(answer_id, user), a.model_dump(exclude={"rev"}), a.rev, user)}


@router.post("/answers/{answer_id}/review")
def post_review(answer_id: str, r: Review, user: dict = Depends(_ANSWERS)) -> dict[str, Any]:
    if user["role"] not in _REVIEWERS[r.kind]:
        raise HTTPException(status_code=403, detail="你的角色不能做这项审核")
    return answers.review(_answer(answer_id, user), r.kind, r.ok, r.note, r.rev, user)


@router.post("/answers/{answer_id}/stop")
def post_stop(answer_id: str, r: Reason, user: dict = Depends(_ANSWERS)) -> dict[str, bool]:
    answers.stop(_answer(answer_id, user), r.reason, user)
    return {"ok": True}


# ---- 账号 ----

@router.put("/accounts/{account_id}")
def put_account(account_id: str, s: Settings, user: dict = Depends(_ACCOUNTS)) -> dict[str, bool]:
    auto.save(_account(account_id, user), s.read, s.limits, user)
    return {"ok": True}


@router.post("/accounts/{account_id}/auto")
def post_auto(account_id: str, s: Switch, user: dict = Depends(_ACCOUNTS)) -> dict[str, bool]:
    auto.switch(_account(account_id, user), s.on, s.permit, s.operator, s.reason, user)
    return {"on": s.on}


@router.post("/accounts/{account_id}/duty")
def post_duty(account_id: str, user: dict = Depends(_WORK)) -> dict[str, Any]:
    return {"until": auto.on_duty(_account(account_id, user), user)}


@router.post("/posts/{post_id}/resume")
def post_resume(post_id: str, user: dict = Depends(_ACCOUNTS)) -> dict[str, bool]:
    auto.resume_post(_found("comment_posts", "post_id", post_id, user, "内容"), user)
    return {"ok": True}
