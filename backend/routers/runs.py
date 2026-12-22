"""评测运行路由。触发=后台线程调用固定 DAG（非 Agent）；进度经 eval_runs + /runs/current 轮询。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from geo.db import col
from geo.scoring.engine import RULE_VERSION

from .. import services
from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("")
def post_run(version: str = "formal", platform: str = "doubao", brand: str | None = None,
             scope: str = "standard", collect_round: int = 1, headless: bool = False,
             product_id: str = "p-huawei-phone",
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    running = col("eval_runs").find_one({"product_id": product_id, "status": "running",
                                         "started_at": {"$gte": datetime.now(timezone.utc) - timedelta(hours=3)}})
    if running:
        raise HTTPException(status_code=409, detail=(
            f"该产品已有评测运行进行中（{running['eval_run_id']}，当前阶段 {running.get('stage', 'collect')}），"
            "请在评测运行页等待或查看进度"))
    # 异步启动：登录/采集失败不再同步抛出，经 /runs/current 的 stage/error 实时反映
    return services.start_run(version, platform=platform, brand=brand, product_id=product_id,
                              scope=scope, collect_round=collect_round, headless=headless)


@router.get("/current")
def get_run_current(product_id: str = "p-huawei-phone",
                    user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """最近一次运行 + 实时进度（采集计数/打分计数/最近诊断/最近报表），前端轮询。"""
    check_product(product_id, user)
    run = col("eval_runs").find({"product_id": product_id}).sort("started_at", -1).limit(1)
    r = next(iter(run), None)
    if not r:
        return {"current": None}
    version, platform = r["question_set_version"], r["platform"]
    rnd = r.get("collect_round", 1)
    started = r.get("started_at")

    qs = list(col("questions").find({"question_set_version": version, "frozen": True,
                                     "product_id": product_id}))
    if r.get("scope") == "quick":
        from collections import defaultdict
        by_layer: dict[str, int] = defaultdict(int)
        for q in qs:
            by_layer[q.get("intent_layer") or "A"] += 1
        total_q = sum(min(2, n) for n in by_layer.values())
    else:
        total_q = len(qs)
    snap_q = {"product_id": product_id, "platform": platform, "collect_round": rnd,
              "question_set_version": version}
    collected = col("eval_snapshots").count_documents(snap_q)
    snap_ids = [s["_id"] for s in col("eval_snapshots").find(snap_q, {"_id": 1})]
    scored = col("scores").count_documents({"product_id": product_id,
                                            "rule_version": RULE_VERSION,
                                            "snapshot_id": {"$in": snap_ids}}) if snap_ids else 0

    drun = next(iter(col("diagnose_runs")
                     .find({"product_id": product_id, "started_at": {"$gte": started}})
                     .sort("started_at", -1).limit(1)), None) if started else None
    rep_count = col("report_runs").count_documents(
        {"product_id": product_id, "created_at": {"$gte": started}}) if started else 0
    last_rep = next(iter(col("report_runs")
                         .find({"product_id": product_id}).sort("created_at", -1).limit(1)), None)

    cur: dict[str, Any] = {
        "eval_run_id": r["eval_run_id"], "eval_number": r.get("eval_number"),
        "status": r["status"], "stage": r.get("stage"), "chain": r.get("chain"),
        "version": version, "platform": platform, "scope": r.get("scope"),
        "collect_round": rnd,
        "started_at": str(started) if started else None,
        "ended_at": str(r["ended_at"]) if r.get("ended_at") else None,
        "error": (r.get("error") or "")[:800] or None,
        "collect_failures": len(r.get("collect_failures") or []),
    }
    return {"current": cur,
            "collect": {"done": collected, "total": total_q},
            "score": {"done": scored, "total": total_q},
            "diagnose": ({"diagnose_run_id": drun["diagnose_run_id"], "status": drun["status"],
                          "gaps": drun.get("gaps"), "facts": drun.get("facts")}
                         if drun else None),
            "report": {"new_count": rep_count,
                       "last_created_at": str(last_rep["created_at"]) if last_rep and last_rep.get("created_at") else None}}


@router.get("")
def get_runs(product_id: str = "p-huawei-phone",
             user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    rs = list(col("eval_runs").find({"product_id": product_id}).sort("started_at", -1).limit(50))
    for r in rs:
        r["_id"] = str(r["_id"])
        for k in ("started_at", "ended_at"):
            if r.get(k):
                r[k] = str(r[k])
    return rs
