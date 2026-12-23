"""固定工作流编排（DAG，非 Agent）。

顺序：seed_questions -> collect -> score -> diagnose -> report（每次运行写 eval_runs 追踪文档）。
每步幂等、可重跑；禁止模型决定下一步（铁律：非 Agent）。
"""
from __future__ import annotations

from typing import Any

from ..collector.doubao import DEFAULT_REPEATS, collect_batch
from ..diagnosis.engine import diagnose
from ..questions.seed import seed_question_set
from ..report.generator import generate_report
from ..runs.trace import (finish_diagnose_run, finish_eval_run, format_exc,
                          stage_eval_run, start_diagnose_run, start_eval_run)
from ..db import col
from ..scoring.engine import RULE_VERSION, TraceabilityError
from ..scoring.persist import load_scoring_inputs, needs_scoring, score_and_store, scoring_key
from ..utils.product_match import BASELINE_PRODUCT_ID, product_name
from ..utils.snapshots import latest_round, next_round, valid_snapshots


def _score_step(version: str | None, platform: str,
                product_id: str) -> dict[str, int]:
    query: dict[str, Any] = {"collect_path": "c_web", "scoring_eligible": True,
                             "platform": platform, "is_sample": {"$ne": True},
                             "product_id": product_id}
    if version:
        query["question_set_version"] = version
    brand_word, fact_entries, brand_match = load_scoring_inputs(product_id)
    key = scoring_key(brand_word, brand_match)
    scored = {s["snapshot_id"]: s for s in
              col("scores").find({"rule_version": RULE_VERSION, "product_id": product_id})}
    done = trace_bad = path_bad = 0
    for snap, _ in valid_snapshots(query):
        if not needs_scoring(snap, scored.get(snap["_id"]), key):
            continue
        try:
            score_and_store(snap, brand_word, fact_entries, brand_match=brand_match)
            done += 1
        except TraceabilityError:
            trace_bad += 1
        except ValueError:
            path_bad += 1
    return {"scored": done, "trace_invalid": trace_bad, "path_rejected": path_bad}


def run_pipeline(version: str = "formal", platform: str = "doubao",
                 do_collect: bool = True, do_score: bool = True, do_diagnose: bool = True,
                 do_report: bool = True, headless: bool = False, make_pdf: bool = False,
                 include_sample: bool = False, brand: str | None = None,
                 *, product_id: str, collect_round: int | None = None,
                 scope: str = "standard", repeats: int = DEFAULT_REPEATS) -> dict[str, Any]:
    """固定 DAG 一次运行；eval_runs 记录 chain/状态/采集失败（每运行一文档）。

    不指定轮次时：要采集就新开一轮，不采集就处理最新一轮。诊断和报表只看这一轮。
    brand 缺省取产品名；产品不存在时直接报错。
    """
    if version == "candidate":
        raise ValueError("candidate 是备选题池，确认后进入 formal 才能运行")
    brand = brand or product_name(product_id)
    if collect_round is None:
        collect_round = (next_round(version, platform, product_id) if do_collect
                         else latest_round(version, platform, product_id, include_sample) or 1)
    run = start_eval_run(product_id, version, platform, scope=scope, collect_round=collect_round,
                         repeats=repeats)
    eval_run_id = run["eval_run_id"]
    summary: dict[str, Any] = {"eval_run_id": eval_run_id, "version": version,
                               "platform": platform, "product_id": product_id,
                               "collect_round": collect_round}
    collect_failures: list[dict[str, Any]] = []
    try:
        # 1. 基线题集入库（幂等；仅基线产品，其它产品用 AI 生成/导入→标准库）
        if product_id == BASELINE_PRODUCT_ID:
            summary["seed"] = seed_question_set(product_id=product_id)

        # 2. 采集（⚠️ 未验证：需登录 + 选择器实测）
        if do_collect:
            stage_eval_run(eval_run_id, "collect")
            results = collect_batch(version, collect_round=collect_round, headless=headless,
                                    scope=scope, product_id=product_id, repeats=repeats)
            collect_failures = [{"question_id": r["question_id"], "repeat": r.get("repeat"), "error": r.get("error", "")}
                                for r in results if not r["ok"]]
            summary["collect"] = {"ok": sum(1 for r in results if r["ok"]), "total": len(results)}

        # 3. 规则打分（r4）
        if do_score:
            stage_eval_run(eval_run_id, "score")
            summary["score"] = _score_step(version, platform, product_id)

        # 4. 缺口诊断（纯规则，每运行一文档 diagnose_runs）
        if do_diagnose:
            stage_eval_run(eval_run_id, "diagnose")
            drun = start_diagnose_run(product_id, version, platform, brand)
            try:
                dres = diagnose(version, platform, entity=brand, product_id=product_id,
                                diagnose_run_id=drun["diagnose_run_id"],
                                diagnose_number=drun["diagnose_number"],
                                collect_round=collect_round)
            except Exception as exc:  # noqa: BLE001
                finish_diagnose_run(drun["diagnose_run_id"], {}, error=format_exc(exc))
                raise
            finish_diagnose_run(drun["diagnose_run_id"], dres)
            summary["diagnose"] = dres

        # 5. 报表
        if do_report:
            stage_eval_run(eval_run_id, "report")
            summary["report"] = generate_report(version, platform, brand_name=brand,
                                                include_sample=include_sample, make_pdf=make_pdf,
                                                product_id=product_id, collect_round=collect_round)
        score_summary = summary.get("score") or {}
        score_issues = sum(score_summary.get(key, 0) for key in ("trace_invalid", "path_rejected"))
        final_status = "partial_failed" if collect_failures or score_issues else "finished"
        finish_eval_run(eval_run_id, final_status, collect_failures=collect_failures,
                        score_summary=score_summary or None)
        summary["status"] = final_status
    except Exception as exc:  # noqa: BLE001
        finish_eval_run(eval_run_id, "failed", collect_failures=collect_failures,
                        score_summary=summary.get("score") or None, error=format_exc(exc))
        raise
    return summary