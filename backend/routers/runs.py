"""评测运行路由。先预估、再确认，任务排队后由执行进程跑固定 DAG（非 Agent）；进度经 /runs SSE 推送。"""
from __future__ import annotations

import json
import time
from typing import Any, Iterator, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from pydantic import BaseModel, Field

from geo.collector import api_engines
from geo.collector.doubao import DEFAULT_REPEATS
from geo.collector.platforms import AUTO
from geo.db import col
from geo.jobs import store, quota
from geo.jobs.estimate import four_weeks
from geo.scoring.engine import RULE_VERSION
from geo.utils.soft_delete import live, audit

from .. import services
from ..deps import ADMIN, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/runs", tags=["runs"])


Platform = Literal[AUTO]  # type: ignore[valid-type]  # 不认识的、不能自动采集的平台直接 422
Scope = Literal[store.SCOPES]  # type: ignore[valid-type]


@router.get("/platforms")
def get_platforms(user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    return services.auto_platforms()


class ApiPreview(BaseModel):
    platform: str
    question: str = Field(min_length=1, max_length=4000)
    mode: Literal["native", "forced"] = "native"


@router.get("/api-engines")
def list_api_engines(user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    """列出本地模板和密钥配置状态，不探测上游。"""
    return api_engines.api_capabilities()


@router.post("/api-engines/preview")
def preview_api_request(payload: ApiPreview,
                        user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """离线检查请求体，不提交任务，不附带鉴权头。"""
    try:
        body = api_engines.prepare_request(payload.platform, payload.question, mode=payload.mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"platform": payload.platform, "mode": payload.mode, "body": body,
            "search_policy": "required" if payload.mode == "forced" else "auto"}


HISTORY_KEYS = ("task_id", "question_id", "text", "strategy", "repeat_idx", "status", "error", "finished_at", "elapsed_s", "cost")


@router.get("/history")
def history(product_id: str, offset: int = Query(0, ge=0),
            user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    query = {"product_id": product_id, "confirmed_at": {"$ne": None}, "kind": None}
    jobs = col("collect_jobs").find(query).sort([("confirmed_at", -1), ("job_id", 1)]).skip(offset).limit(21)
    entries = list(jobs)
    return {"more": len(entries) > 20, "jobs": [services.job_view(j) for j in entries[:20]]}


@router.get("/history/{job_id}")
def history_detail(job_id: str, product_id: str, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    job = col("collect_jobs").find_one({"product_id": product_id, "job_id": job_id, "kind": None,
                                        "confirmed_at": {"$ne": None}})
    if not job:
        raise HTTPException(404, "未找到采集任务")
    tasks = list(col("collect_tasks").find({"job_id": job_id, "product_id": product_id},
                                          {"_id": 0, **dict.fromkeys(HISTORY_KEYS, 1)}).sort("seq", 1))
    ids = {s["task_id"]: str(s["_id"]) for s in col("eval_snapshots").find(live({
        "product_id": product_id, "task_id": {"$in": [t["task_id"] for t in tasks]}}), {"task_id": 1})}
    return {"job": services.job_view(job), "tasks": [{**{k: t.get(k) for k in HISTORY_KEYS}, "reason": store.reason_of(t.get("error")), "snapshot_id": ids.get(t["task_id"])} for t in tasks]}


@router.get("/four-weeks")
def get_four_weeks(product_id: str = Query(...), user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """按开着的定时计划，四周一共要问多少次。"""
    check_product(product_id, user)
    return four_weeks(product_id)


@router.get("/monthly-cap")
def read_cap(product_id: str, platform: Platform, user: dict = Depends(require_role(ADMIN))) -> dict[str, int]:
    check_product(product_id, user)
    return {"limit": quota.monthly_cap(platform, product_id), "global_limit": quota.PER_MONTH,
            "remaining": quota.remaining(platform, product_id)["month"]}


@router.put("/monthly-cap")
def save_cap(product_id: str, platform: Platform, limit: int = Query(ge=0, le=quota.PER_MONTH),
             user: dict = Depends(require_role(ADMIN))) -> dict[str, int]:
    check_product(product_id, user)
    col("settings").update_one({"_id": f"collection_cap:{product_id}:{platform}"}, {"$set": {"limit": limit}}, upsert=True)
    audit("collection_cap", actor=user, target=product_id, detail={"platform": platform, "limit": limit})
    return read_cap(product_id, platform, user)


@router.post("/estimate")
def post_estimate(version: str = "formal", platform: Platform = "doubao",
                  scope: Scope = "standard",
                  repeats: int = Query(DEFAULT_REPEATS, ge=1, le=10),
                  product_id: str = Query(...),
                  user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """第一步：看预估。返回的 job_id 用来确认；problems 不为空时不能开始。"""
    check_product(product_id, user)
    return services.estimate_run(version, platform, product_id=product_id, scope=scope, repeats=repeats)


@router.post("")
def post_run(job_id: str = "", confirm: bool = False, product_id: str = Query(...),
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """第二步：确认后才开始。没有确认标记，或者没看过预估，一律 409。"""
    check_product(product_id, user)
    if not confirm or not job_id:
        raise HTTPException(status_code=409, detail="请先看预估，再确认开始采集")
    check_doc("collect_jobs", {"job_id": job_id}, user)
    return services.start_run(job_id, user)


@router.post("/jobs/{job_id}/{action}")
def post_job_action(job_id: str, action: Literal["pause", "resume", "cancel"],
                    user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    if not check_doc("collect_jobs", {"job_id": job_id}, user):
        raise HTTPException(status_code=404, detail="采集任务不存在")
    if action == "pause" and not store.pause(job_id, "manual", user):
        raise HTTPException(status_code=409, detail="这个任务已经停下或者结束了")
    if action == "resume":
        store.resume(job_id, user)
    if action == "cancel":
        store.cancel(job_id, user)
    return services.job_view(store.get_job(job_id))


def _current_payload(product_id: str) -> dict[str, Any]:
    """采集任务 + 最近一次运行 + 本轮实时计数（计数一律以 started_at 为界，只数本轮新产出）。"""
    jobs = {"jobs": services.list_jobs(product_id), "worker_alive": store.worker_alive()}
    run = col("eval_runs").find({"product_id": product_id, "chain": "collect"}).sort("started_at", -1).limit(1)  # 只重出报表的不算
    r = next(iter(run), None)
    if not r:
        return {"current": None, **jobs}
    version, platform = r["question_set_version"], r["platform"]
    rnd = r.get("collect_round", 1)
    started = r["started_at"]

    qs = list(col("questions").find(live({"question_set_version": version, "frozen": True,
                                          "product_id": product_id})))
    if r.get("scope") == "quick":
        from collections import defaultdict
        by_layer: dict[str, int] = defaultdict(int)
        for q in qs:
            by_layer[q.get("intent_layer") or ""] += 1
        total_q = sum(min(2, n) for n in by_layer.values())
    else:
        total_q = len(qs)
    total_q *= r.get("repeats") or 1  # 进度按回答数算
    if job := col("collect_jobs").find_one({"eval_run_id": r["eval_run_id"]}, {"total": 1}):
        total_q = job["total"]  # 确认时定下的次数，之后题库增减不影响
    snap_q = {"product_id": product_id, "platform": platform, "collect_round": rnd,
              "question_set_version": version,
              "$or": [{"collected_at": {"$gte": started}}, {"imported_at": {"$gte": started}}]}  # 人工录入的，提问时间在导入之前
    collected = [s["_id"] for s in col("eval_snapshots").find(snap_q, {"_id": 1})]
    mine = {"product_id": product_id, "platform": platform}  # 同一品牌可以同时采两个平台，各数各的
    # 打分会顺带重打以前的轮次，只数这一轮的
    scored = col("scores").count_documents({"snapshot_id": {"$in": collected}, "rule_version": RULE_VERSION,
                                            "computed_at": {"$gte": started}})

    drun = next(iter(col("diagnose_runs")
                     .find({**mine, "started_at": {"$gte": started}, "special": {"$ne": True}})
                     .sort("started_at", -1).limit(1)), None)
    rep_count = col("report_runs").count_documents({**mine, "created_at": {"$gte": started}})
    last_rep = next(iter(col("report_runs")
                         .find(mine).sort("created_at", -1).limit(1)), None)

    cur: dict[str, Any] = {
        "eval_run_id": r["eval_run_id"], "eval_number": r.get("eval_number"),
        "status": r["status"], "stage": r.get("stage"), "chain": r.get("chain"),
        "version": version, "platform": platform, "scope": r.get("scope"),
        "collect_round": rnd, "repeats": r.get("repeats") or 1,
        "started_at": str(started),
        "ended_at": str(r["ended_at"]) if r.get("ended_at") else None,
        "error": (r.get("error") or "")[:800] or None,
        "collect_failures": len(r.get("collect_failures") or []),
    }
    return {"current": cur, **jobs,
            "collect": {"done": len(collected), "total": total_q},
            "score": {"done": scored, "total": total_q},
            "diagnose": ({"diagnose_run_id": drun["diagnose_run_id"], "status": drun["status"],
                          "gaps": drun.get("gaps"), "facts": drun.get("facts")}
                         if drun else None),
            "report": {"new_count": rep_count,
                       "last_created_at": str(last_rep["created_at"]) if last_rep and last_rep.get("created_at") else None}}


@router.get("/current")
def get_run_current(product_id: str = Query(...),
                    user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    return _current_payload(product_id)


@router.get("/stream")
def run_stream(request: Request, product_id: str = Query(...),
               user: dict = Depends(require_role(ADMIN, OPERATOR))) -> StreamingResponse:
    """SSE：只在进度变化时推送；空闲时发心跳注释保持连接。前端 EventSource 增量渲染。"""
    check_product(product_id, user)

    def allowed() -> bool:
        """连着的时候账号可能被删、登出或取消授权，每次都重新查。"""
        try:
            check_product(product_id, require_role(ADMIN, OPERATOR)(request))
            return True
        except HTTPException:
            return False

    def gen() -> Iterator[str]:
        last_key: str | None = None
        idle = 0
        while allowed():
            payload = _current_payload(product_id)
            key = json.dumps(payload, ensure_ascii=False, default=str)
            running = any(j["status"] in store.ACTIVE for j in payload["jobs"])
            if key != last_key:
                yield f"data: {key}\n\n"
                last_key = key
                idle = 0
            else:
                idle += 1
                if idle >= 8:
                    yield ": ping\n\n"
                    idle = 0
            time.sleep(1.0 if running else 3.0)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("")
def get_runs(product_id: str = Query(...),
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    rs = list(col("eval_runs").find({"product_id": product_id}).sort("started_at", -1).limit(50))
    for r in rs:
        r["_id"] = str(r["_id"])
        for k in ("started_at", "ended_at"):
            if r.get(k):
                r[k] = str(r[k])
    return rs
