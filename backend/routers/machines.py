"""采集机：管理员登记和停用；采集机自己来领问题、交回答。docs/31 §5.2。

/machine 下面的接口只认采集机的钥匙，不认登录的账号；钥匙也只能用在这几个接口上。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError

from geo.jobs import machines, remote

from ..deps import ADMIN, require_role

router = APIRouter(tags=["machines"])


class MachineIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.get("/machines")
def get_machines(user: dict = Depends(require_role(ADMIN))) -> list[dict[str, Any]]:
    return machines.listing()


@router.post("/machines")
def post_machine(m: MachineIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """登记一台。钥匙只在这里给一次。"""
    return machines.add(m.name.strip() or "采集机", user)


@router.post("/machines/{machine_id}/stop")
def post_machine_stop(machine_id: str, user: dict = Depends(require_role(ADMIN))) -> dict[str, bool]:
    if not machines.stop(machine_id, user):
        raise HTTPException(status_code=404, detail="没有这台采集机，或者已经停用了")
    return {"ok": True}


# ---- 下面是采集机用的 ----
def this_machine(authorization: str = Header("")) -> dict[str, Any]:
    if not (m := machines.by_token(authorization.removeprefix("Bearer ").strip())):
        raise HTTPException(status_code=401, detail="钥匙不对，或者这台采集机已经停用")
    return m


class RunIn(BaseModel):
    run: str = Field(pattern=r"^[0-9a-f]{8}$")  # 这次启动的编号


class PollIn(RunIn):
    ready: list[str] = Field(default=[], max_length=10)  # 已经打开浏览器、登录好的平台


@router.post("/machine/poll")
def post_poll(b: PollIn, m: dict = Depends(this_machine)) -> dict[str, Any]:
    return remote.poll(m, b.run, b.ready)


@router.post("/machine/alive")
def post_alive(b: RunIn, m: dict = Depends(this_machine)) -> dict[str, bool]:
    remote.alive(m, b.run)
    return {"ok": True}


class ResultIn(RunIn):
    task_id: str
    text: str = Field("", max_length=200_000)
    cited_urls: list[str] = Field(default=[], max_length=300)
    captcha: int = Field(0, ge=0, le=100)
    latency_s: float = Field(0, ge=0, le=7200)
    sent_ago_s: float | None = Field(None, ge=0, le=7200)  # 问题是几秒前真正发出去的。没发出去就是空
    shot: str | None = Field(None, max_length=12_000_000)  # 截图，PNG 的 base64
    error: str | None = Field(None, max_length=200)
    pause: Literal["captcha", "rate_limited", "login"] | None = None


@router.post("/machine/result")
async def post_result(request: Request, m: dict = Depends(this_machine)) -> dict[str, bool]:
    """带截图，可能有十几兆，所以先认钥匙再读内容。"""
    try:
        b = ResultIn.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(status_code=422, detail="交来的内容不对") from None
    return {"ok": await run_in_threadpool(remote.result, m, b.run, b.model_dump())}


class StuckIn(RunIn):
    job_id: str
    kind: Literal["login", "captcha"]
    detail: str = Field("", max_length=200)


@router.post("/machine/stuck")
def post_stuck(b: StuckIn, m: dict = Depends(this_machine)) -> dict[str, bool]:
    remote.stuck(m, b.run, b.job_id, b.kind, b.detail)
    return {"ok": True}
