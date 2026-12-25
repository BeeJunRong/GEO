"""运行追踪（每运行一文档）：eval_runs / diagnose_runs。docs/09 §1、ADR-002 抽检政策的数据基础。

状态机：running → finished|partial_failed|failed；start 写 started_at，finish 写 ended_at。
partial_failed 表示后续节点已执行，但至少一项采集或打分失败，不能展示为完全成功。
"""
from __future__ import annotations

import traceback as _tb
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.soft_delete import live

DEFAULT_CHAIN = ["collect", "score", "diagnose", "report"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _next_number(product_id: str, field: str, coll: str) -> int:
    docs = col(coll).find({"product_id": product_id}, {field: 1})
    return max((d.get(field, 0) for d in docs), default=0) + 1


def start_eval_run(product_id: str, question_set_version: str, platform: str,
                   scope: str = "standard", collect_round: int = 1,
                   chain: list[str] | None = None, repeats: int = 1) -> dict[str, Any]:
    doc = {
        "eval_run_id": f"er-{uuid.uuid4().hex[:8]}",
        "product_id": product_id,
        "eval_number": _next_number(product_id, "eval_number", "eval_runs"),
        "question_set_version": question_set_version,
        "platform": platform,
        "scope": scope,
        "collect_round": collect_round,
        "repeats": repeats,
        "chain": chain or DEFAULT_CHAIN,
        "status": "running",
        "started_at": _now(),
    }
    col("eval_runs").insert_one(doc)
    return doc


def stage_eval_run(eval_run_id: str, stage: str) -> None:
    col("eval_runs").update_one({"eval_run_id": eval_run_id}, {"$set": {"stage": stage}})


def finish_eval_run(eval_run_id: str, status: str = "finished",
                    collect_failures: list[dict[str, Any]] | None = None,
                    score_summary: dict[str, Any] | None = None,
                    error: str | None = None) -> None:
    upd: dict[str, Any] = {"status": status, "ended_at": _now()}
    if collect_failures:
        upd["collect_failures"] = collect_failures
    if score_summary is not None:
        upd["score_summary"] = score_summary
    if error:
        upd["error"] = error
    col("eval_runs").update_one({"eval_run_id": eval_run_id}, {"$set": upd})


def start_diagnose_run(product_id: str, question_set_version: str, platform: str,
                       entity: str, special: bool = False) -> dict[str, Any]:
    doc = {
        "diagnose_run_id": f"dr-{uuid.uuid4().hex[:8]}",
        "product_id": product_id,
        "diagnose_number": _next_number(product_id, "diagnose_number", "diagnose_runs"),
        "question_set_version": question_set_version,
        "platform": platform,
        "entity": entity,
        "special": special,
        "status": "running",
        "started_at": _now(),
    }
    col("diagnose_runs").insert_one(doc)
    return doc


def finish_diagnose_run(diagnose_run_id: str, result: dict[str, Any],
                        error: str | None = None) -> None:
    if error:
        upd = {"status": "failed", "ended_at": _now(), "error": error}
    else:
        upd = {"status": "finished", "ended_at": _now(),
               "by_type": result.get("by_type", {}), "facts": result.get("facts", 0),
               "gaps": result.get("gaps", 0), "gaps_detail": result.get("gaps_detail", []),
               "snapshots": result.get("snapshots", 0), "collect_round": result.get("collect_round")}
    col("diagnose_runs").update_one({"diagnose_run_id": diagnose_run_id}, {"$set": upd})


def diagnose_runs(scope: dict[str, Any]) -> list[dict[str, Any]]:
    """做完的诊断，新的在前。最新一次可能没有缺口，所以不能从缺口里找。

    专项诊断看的是当时那一轮，可能比最新的旧，不列进来：不然缺口列表会退回旧的一轮。它的结果在专项诊断里看。
    """
    return list(col("diagnose_runs").find(live({**scope, "status": "finished", "special": {"$ne": True}})).sort("diagnose_number", -1))


def format_exc(exc: BaseException) -> str:
    return "".join(_tb.format_exception(type(exc), exc, exc.__traceback__))
