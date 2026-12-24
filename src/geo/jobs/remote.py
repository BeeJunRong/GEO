"""采集机领活、交活时，服务器这边做的事。限额、间隔、暂停、存回答都和执行进程自己问时是同一套代码。docs/31 §5.2。"""
from __future__ import annotations

import base64
import binascii
import uuid
from typing import Any

from ..collector import doubao
from ..collector.answers import Answer, CollectError
from ..db import col
from ..utils.product_match import ProductNotFound
from . import quota, store, worker
from .machines import _now
from .store import ACTIVE, LEASE

PNG = b"\x89PNG\r\n\x1a\n"


def name_of(machine: dict[str, Any], run: str) -> str:
    """每次启动换一个名字：上次没交的活，过了租约才会重新领。"""
    return f"{machine['machine_id']}:{run}"


def alive(machine: dict[str, Any], run: str) -> None:
    col("machines").update_one({"machine_id": machine["machine_id"]}, {"$set": {"last_seen": _now()}})
    for name in ("collect_tasks", "collect_limits"):
        col(name).update_many({"lease_owner": name_of(machine, run)}, {"$set": {"lease_until": store._now() + LEASE}})


def poll(machine: dict[str, Any], run: str, ready: list[str]) -> dict[str, Any]:
    """现在做什么：idle 没活，open 先打开浏览器登录好，wait 等几秒，ask 去问这一条。"""
    me = name_of(machine, run)
    for lost in col("collect_tasks").find({"status": "running", "lease_owner": me}):  # 来领新的，说明上一条没有收到，或者没交成
        store.release_task(lost, me)
    alive(machine, run)
    jobs = col("collect_jobs").find({"status": {"$in": ACTIVE}, "platform": {"$in": machine["platforms"]}, "kind": None, "manual": None}).sort("confirmed_at", 1)
    for job in jobs:
        platform, job_id = job["platform"], job["job_id"]
        if not store.has_claimable(job_id) or not store.hold_browser(platform, me):
            continue
        if not col("products").find_one({"product_id": job["product_id"], "deleted_at": None}):
            continue  # 品牌删了，由执行进程去取消
        if platform not in ready:
            return {"state": "open", "platform": platform, "job_id": job_id}
        if gap := quota.web_gap(platform):
            return {"state": "wait", "seconds": round(gap, 1)}
        while task := store.claim_task(job_id, me):
            if worker.saved_before(job, task):
                continue
            if not worker.reserve_or_stop(job, task, me):
                break
            quota.mark_sent(platform)  # 先按现在算，交回答时再改成真正发出去的时间
            return {"state": "ask", "platform": platform, "task": {k: task[k] for k in ("task_id", "question_id", "text", "collect_round")}}
    for platform in machine["platforms"]:
        store.release_browser(platform, me)
    return {"state": "idle"}


def _screenshot(shot: str) -> str | None:
    try:
        data = base64.b64decode(shot, validate=True)
    except binascii.Error:
        return None
    if not data.startswith(PNG):
        return None
    doubao.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = doubao.SCREENSHOT_DIR / f"machine_{uuid.uuid4().hex}.png"
    path.write_bytes(data)
    return str(path)


def result(machine: dict[str, Any], run: str, b: dict[str, Any]) -> bool:
    """交一条。租约过了、已经归别人的不收，返回 False。"""
    me = name_of(machine, run)
    task = col("collect_tasks").find_one({"task_id": b["task_id"], "status": "running", "lease_owner": me})
    if not task:
        return False
    job = store.get_job(task["job_id"])
    if b.get("sent_ago_s") is not None:
        quota.mark_sent(job["platform"], ago_s=b["sent_ago_s"])
    usage = {"captcha": b["captcha"]}
    if b.get("error"):
        worker.not_asked(job, task, me, CollectError(b["error"], pause=b.get("pause"), usage=usage), b["latency_s"])
        return True
    urls = [u for u in b["cited_urls"] if u.lower().startswith(("http://", "https://"))]
    ans = Answer(b["text"], doubao.MODEL, urls, usage=usage, latency_s=b["latency_s"], cited_urls_status=doubao._sources_status(urls),
                 screenshot_path=_screenshot(b["shot"]) if b.get("shot") else None)
    try:
        worker.keep(job, task, ans)
    except CollectError as exc:  # 空回答
        worker.not_asked(job, task, me, exc, b["latency_s"])
    except ProductNotFound:  # 问的时候品牌被删了
        return False
    return True


def stuck(machine: dict[str, Any], run: str, job_id: str, kind: str, detail: str) -> None:
    """浏览器打不开，或者没有登录：任务停下来叫人。只能停自己正在开浏览器的那个平台。"""
    job = store.get_job(job_id)
    mine = col("collect_limits").find_one({"_id": f"browser:{job['platform']}", "lease_owner": name_of(machine, run)})
    if mine and job["platform"] in machine["platforms"] and job["status"] in ACTIVE and not job.get("kind") and not job.get("manual"):
        store.pause(job_id, kind, detail=detail)
    for platform in machine["platforms"]:
        store.release_browser(platform, name_of(machine, run))
