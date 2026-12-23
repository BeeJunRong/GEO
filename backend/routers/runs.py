"""评测运行路由。触发=后台线程调用固定 DAG（非 Agent）；进度经 eval_runs + /runs SSE 推送。"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from geo.collector.doubao import DEFAULT_REPEATS
from geo.db import col
from geo.scoring.engine import RULE_VERSION
from geo.utils.soft_delete import live

from .. import services
from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(prefix="/runs", tags=["runs"])


def _active_run(product_id: str) -> dict[str, Any] | None:
    """仍在进行的运行。超过每遍 3 小时的视为已中断，重复次数越多允许的时间越长。"""
    now = datetime.now(timezone.utc)
    for r in col("eval_runs").find({"product_id": product_id, "status": "running"}).sort("started_at", -1):
        started = r["started_at"]
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if now - started <= timedelta(hours=3 * max(1, r.get("repeats") or 1)):
            return r
    return None


@router.post("")
def post_run(version: str = "formal", platform: str = "doubao", brand: str | None = None,
             scope: str = "standard", collect_round: int | None = None, headless: bool = False,
             repeats: int = Query(DEFAULT_REPEATS, ge=1, le=10),
             product_id: str = Query(...),
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    if version == "candidate":
        raise HTTPException(status_code=422, detail="候选库仅用于准备，确认后进入 formal 再运行")
    check_product(product_id, user)
    running = _active_run(product_id)
    if running:
        raise HTTPException(status_code=409, detail=(
            f"该产品已有评测运行进行中（{running['eval_run_id']}，当前阶段 {running.get('stage', 'collect')}），"
            "请在评测运行页等待或查看进度"))
    # 异步启动：登录/采集失败不再同步抛出，经 /runs/stream 的 stage/error 实时反映
    return services.start_run(version, platform=platform, brand=brand, product_id=product_id,
                              scope=scope, collect_round=collect_round, headless=headless,
                              repeats=repeats)


def _current_payload(product_id: str) -> dict[str, Any]:
    """最近一次运行 + 本轮实时计数（计数一律以 started_at 为界，只数本轮新产出）。"""
    run = col("eval_runs").find({"product_id": product_id}).sort("started_at", -1).limit(1)
    r = next(iter(run), None)
    if not r:
        return {"current": None}
    version, platform = r["question_set_version"], r["platform"]
    rnd = r.get("collect_round", 1)
    started = r["started_at"]

    qs = list(col("questions").find(live({"question_set_version": version, "frozen": True,
                                          "product_id": product_id})))
    if r.get("scope") == "quick":
        from collections import defaultdict
        by_layer: dict[str, int] = defaultdict(int)
        for q in qs:
            by_layer[q.get("intent_layer") or "A"] += 1
        total_q = sum(min(2, n) for n in by_layer.values())
    else:
        total_q = len(qs)
    total_q *= r.get("repeats") or 1  # 进度按回答数算
    snap_q = {"product_id": product_id, "platform": platform, "collect_round": rnd,
              "question_set_version": version, "collected_at": {"$gte": started}}
    collected = col("eval_snapshots").count_documents(snap_q)
    scored = col("scores").count_documents({"product_id": product_id, "rule_version": RULE_VERSION,
                                            "computed_at": {"$gte": started}})

    drun = next(iter(col("diagnose_runs")
                     .find({"product_id": product_id, "started_at": {"$gte": started}})
                     .sort("started_at", -1).limit(1)), None)
    rep_count = col("report_runs").count_documents(
        {"product_id": product_id, "created_at": {"$gte": started}})
    last_rep = next(iter(col("report_runs")
                         .find({"product_id": product_id}).sort("created_at", -1).limit(1)), None)

    cur: dict[str, Any] = {
        "eval_run_id": r["eval_run_id"], "eval_number": r.get("eval_number"),
        "status": r["status"], "stage": r.get("stage"), "chain": r.get("chain"),
        "version": version, "platform": platform, "scope": r.get("scope"),
        "collect_round": rnd, "repeats": r.get("repeats") or 1,
        "started_at": str(started),
        "ended_at": str(r["ended_at"]) if r.get("ended_at") else None,
        "error": (r.get("error") or "")[:800] or None,
        "collect_failures": len(r.get("collect_failures") or []),
        "score_invalid": sum((r.get("score_summary") or {}).get(key, 0)
                             for key in ("trace_invalid", "path_rejected")),
        "score_summary": r.get("score_summary") or {},
    }
    return {"current": cur,
            "collect": {"done": collected, "total": total_q},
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
def run_stream(product_id: str = Query(...),
               user: dict = Depends(require_role(ADMIN, OPERATOR))) -> StreamingResponse:
    """SSE：只在进度变化时推送；空闲时发心跳注释保持连接。前端 EventSource 增量渲染。"""
    check_product(product_id, user)

    def gen() -> Iterator[str]:
        last_key: str | None = None
        idle = 0
        while True:
            payload = _current_payload(product_id)
            key = json.dumps(payload, ensure_ascii=False, default=str)
            running = bool(payload.get("current") and payload["current"]["status"] == "running")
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
