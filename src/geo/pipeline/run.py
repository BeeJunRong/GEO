"""固定工作流编排（DAG，非 Agent）。

顺序：seed_questions -> collect -> score -> report。
每步幂等、可重跑；禁止模型决定下一步（铁律：非 Agent）。
"""
from __future__ import annotations

from typing import Any

from ..collector.doubao import collect_batch
from ..questions.seed import seed_question_set
from ..report.generator import generate_report
from ..db import col
from ..scoring.engine import RULE_VERSION, TraceabilityError
from ..scoring.persist import load_scoring_inputs, score_and_store


def _score_step(version: str | None, platform: str,
                product_id: str = "p-huawei-phone") -> dict[str, int]:
    query: dict[str, Any] = {"collect_path": "c_web", "scoring_eligible": True,
                             "platform": platform, "is_sample": {"$ne": True},
                             "product_id": product_id}
    if version:
        query["question_set_version"] = version
    brand_word, fact_entries = load_scoring_inputs(product_id)
    scored_at = {s["snapshot_id"]: s.get("computed_at") for s in
                 col("scores").find({"rule_version": RULE_VERSION, "product_id": product_id})}
    done = trace_bad = path_bad = 0
    for snap in col("eval_snapshots").find(query):
        prev = scored_at.get(snap["_id"])
        if prev is not None and prev >= snap.get("collected_at"):
            continue
        try:
            score_and_store(snap, brand_word, fact_entries)
            done += 1
        except TraceabilityError:
            trace_bad += 1
        except ValueError:
            path_bad += 1
    return {"scored": done, "trace_invalid": trace_bad, "path_rejected": path_bad}


def run_pipeline(version: str = "v1", platform: str = "doubao",
                 do_collect: bool = True, do_score: bool = True, do_report: bool = True,
                 headless: bool = False, make_pdf: bool = False,
                 include_sample: bool = False, brand: str = "华为手机",
                 product_id: str = "p-huawei-phone") -> dict[str, Any]:
    summary: dict[str, Any] = {"version": version, "platform": platform, "product_id": product_id}

    # 1. 问句集入库（幂等）
    summary["seed"] = seed_question_set()

    # 2. 采集（⚠️ 未验证：需登录 + 选择器实测）
    if do_collect:
        results = collect_batch(version, headless=headless, product_id=product_id)
        summary["collect"] = {"ok": sum(1 for r in results if r["ok"]), "total": len(results)}

    # 3. 规则打分
    if do_score:
        summary["score"] = _score_step(version, platform, product_id)

    # 4. 报表
    if do_report:
        summary["report"] = generate_report(version, platform, brand_name=brand,
                                            include_sample=include_sample, make_pdf=make_pdf,
                                            product_id=product_id)
    return summary