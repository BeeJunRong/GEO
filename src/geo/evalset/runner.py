"""考一份题：逐题让系统作答、计分、记下当时的版本。不写客户的打分数据，也不自己存结果。"""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from ..llm.client import service_failures
from .gate import NO_SERVICE_LIMIT
from .metrics import K2, UNAVAILABLE, score_exam

NOT_MEASURED: K2 = {"mentioned": UNAVAILABLE, "recommend": UNAVAILABLE, "rank": UNAVAILABLE, "facts": UNAVAILABLE}


def _paper_sha(items: list[dict[str, Any]], golds: dict[str, K2]) -> str:
    """题目和标准答案的指纹：两次考的是不是同一份题。"""
    paper = sorted((it["item_id"], it["answer"], it.get("facts_version") or "", golds[it["item_id"]]) for it in items)
    return hashlib.sha256(json.dumps(paper, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def run_exam(items: list[dict[str, Any]], golds: dict[str, K2], facts_by_version: dict[str, list[dict[str, Any]]],
             system: Callable[[dict[str, Any], list[dict[str, Any]]], K2], meta: dict[str, Any],
             workers: int = 1) -> dict[str, Any]:
    """meta 由调用方给：set、llm、model、claim_mode、claim_llm、code_version、rule_version、label_source。

    workers：同时考几题，只影响快慢，不影响成绩。
    模型服务出问题的题已经多到成绩不算数时，剩下的不再考，记「没有测到」，skipped 是有几题没考。
    封存份（或混进了真实的封存题）只返回总分：不带题号、答案和报错内容。
    """
    lock, hit = threading.Lock(), 0  # hit：已经有几题碰到服务问题

    def answer(it: dict[str, Any]) -> tuple[K2, str | None, bool | None]:
        """(作答, 报错, 有没有碰到模型服务连不上或超时；没考的是 None)。失败次数按线程记，一题从头到尾在一个线程里。"""
        nonlocal hit
        if hit > len(items) * NO_SERVICE_LIMIT:
            return NOT_MEASURED, "模型服务没有回应，考试提前结束，这题没有考", None
        before = service_failures()
        facts = facts_by_version[it["facts_version"]] if it.get("facts_version") else []
        try:
            out, error = system(it, facts), None
        except Exception as e:  # noqa: BLE001  一题出错不该让整场作废，按「没有测到」计
            out, error = NOT_MEASURED, f"{type(e).__name__}: {e}"
        failed = service_failures() != before
        with lock:
            hit += failed
        return out, error, failed

    with ThreadPoolExecutor(workers) as pool:
        done = dict(zip([it["item_id"] for it in items], pool.map(answer, items), strict=True))
    outputs = {i: out for i, (out, _, _) in done.items()}
    errors = {i: error for i, (_, error, _) in done.items() if error}
    skipped = sum(failed is None for _, _, failed in done.values())
    no_service = sum(bool(failed) for _, _, failed in done.values())

    result = score_exam(items, golds, outputs)
    status = result.pop("status")
    run = {"run_id": f"ex-{uuid.uuid4().hex[:8]}", "at": datetime.now(timezone.utc), **meta,
           "fact_versions": sorted({it["facts_version"] for it in items if it.get("facts_version")}),
           "items_sha256": _paper_sha(items, golds), **result,
           "errors": len(errors) - skipped, "no_service": no_service, "skipped": skipped}
    # 难题在公开仓库里，谈不上封存，所以只看真实回答
    if meta["set"] == "sealed" or any(it["split"] == "sealed" and it["source"] != "hard" for it in items):
        return run
    return {**run, "status": status, "answers": {
        it["item_id"]: {"case_type": it.get("case_type"), "gold": golds[it["item_id"]],
                        "output": outputs[it["item_id"]], "error": errors.get(it["item_id"])} for it in items}}
