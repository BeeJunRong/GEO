"""考一份题：逐题让系统作答、计分、记下当时的版本。不写客户的打分数据，也不自己存结果。"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from ..llm.client import service_failures
from .metrics import K2, UNAVAILABLE, score_exam

NOT_MEASURED: K2 = {"mentioned": UNAVAILABLE, "recommend": UNAVAILABLE, "rank": UNAVAILABLE, "facts": UNAVAILABLE}


def _paper_sha(items: list[dict[str, Any]], golds: dict[str, K2]) -> str:
    """题目和标准答案的指纹：两次考的是不是同一份题。"""
    paper = sorted((it["item_id"], it["answer"], it.get("facts_version") or "", golds[it["item_id"]]) for it in items)
    return hashlib.sha256(json.dumps(paper, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def run_exam(items: list[dict[str, Any]], golds: dict[str, K2], facts_by_version: dict[str, list[dict[str, Any]]],
             system: Callable[[dict[str, Any], list[dict[str, Any]]], K2], meta: dict[str, Any]) -> dict[str, Any]:
    """meta 由调用方给：set、llm、model、claim_mode、code_version、rule_version、label_source。

    封存份（或混进了真实的封存题）只返回总分：不带题号、答案和报错内容。
    """
    outputs: dict[str, K2] = {}
    errors: dict[str, str] = {}
    no_service = 0  # 有几题碰到模型服务连不上或超时
    for it in items:
        before = service_failures()
        facts = facts_by_version[it["facts_version"]] if it.get("facts_version") else []
        try:
            outputs[it["item_id"]] = system(it, facts)
        except Exception as e:  # noqa: BLE001  一题出错不该让整场作废，按「没有测到」计
            outputs[it["item_id"]] = NOT_MEASURED
            errors[it["item_id"]] = f"{type(e).__name__}: {e}"
        no_service += service_failures() != before

    result = score_exam(items, golds, outputs)
    status = result.pop("status")
    run = {"run_id": f"ex-{uuid.uuid4().hex[:8]}", "at": datetime.now(timezone.utc), **meta,
           "fact_versions": sorted({it["facts_version"] for it in items if it.get("facts_version")}),
           "items_sha256": _paper_sha(items, golds), **result, "errors": len(errors), "no_service": no_service}
    # 难题在公开仓库里，谈不上封存，所以只看真实回答
    if meta["set"] == "sealed" or any(it["split"] == "sealed" and it["source"] != "hard" for it in items):
        return run
    return {**run, "status": status, "answers": {
        it["item_id"]: {"case_type": it.get("case_type"), "gold": golds[it["item_id"]],
                        "output": outputs[it["item_id"]], "error": errors.get(it["item_id"])} for it in items}}
