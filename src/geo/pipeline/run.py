"""固定工作流编排（DAG，非 Agent）。

顺序：seed_questions -> collect -> score -> diagnose -> report（每次运行写 eval_runs 追踪文档）。
每步幂等、可重跑；禁止模型决定下一步（铁律：非 Agent）。
"""
from __future__ import annotations

from typing import Any, Callable

from ..collector.doubao import DEFAULT_REPEATS
from ..collector.platforms import channel_of
from ..diagnosis.engine import diagnose
from ..jobs.store import OPEN, JobError, JobStopped
from ..jobs.worker import collect_now
from ..questions.seed import seed_question_set
from ..report.generator import generate_report
from ..runs.trace import (finish_diagnose_run, finish_eval_run, format_exc,
                          stage_eval_run, start_diagnose_run, start_eval_run)
from ..db import col
from ..facts.versions import fact_marks
from ..llm import usage
from ..llm.client import service_failures, service_replies
from ..scoring.engine import RULE_VERSION, TraceabilityError
from ..scoring.persist import carry_over, load_scoring_inputs, needs_scoring, relayer, score_and_store, scoring_key
from ..utils.product_match import BASELINE_PRODUCT_ID, product_name
from ..utils.snapshots import latest_round, next_round, round_filter, valid_snapshots

STOP_AFTER = 3  # 连续几条回答都碰到模型连不上或超时，就不再往下打


class ModelDown(JobError):
    """模型服务没有回应，这次打分停在半路。打好的分已经存下。"""


def _score_step(version: str | None, platform: str, product_id: str,
                rounds: set[int] | None = None, tick: Callable[[int, int], None] | None = None,
                own: int | None = None) -> dict[str, int]:
    """补打该打的回答。rounds 不填就是全部轮次，还在采的那一轮除外。模型服务没有回应时抛 ModelDown，不再一条条等满。

    tick(打完几条, 一共几条)：每打一条前和全部打完时各调用一次，它抛错就停。
    own：马上要用它出报表的那一轮，没采完也打。
    """
    query: dict[str, Any] = {"collect_path": channel_of(platform), "scoring_eligible": True,
                             "platform": platform, "is_sample": {"$ne": True},
                             "product_id": product_id}
    if version:
        query["question_set_version"] = version
    if rounds:
        query["$or"] = [{"collect_round": round_filter(r)} for r in sorted(rounds)]
    asking = [] if rounds else [(j["question_set_version"], j["collect_round"]) for j in col("collect_jobs").find(
        {"product_id": product_id, "platform": platform, "kind": None, "status": {"$in": OPEN}, "stage": None,
         "collect_round": {"$ne": own}})]
    brand_word, fact_entries, brand_match = load_scoring_inputs(product_id)
    key, marks = scoring_key(brand_word, brand_match), fact_marks(fact_entries)
    carry_over(product_id)
    scored = {s["snapshot_id"]: s for s in
              col("scores").find({"rule_version": RULE_VERSION, "product_id": product_id})}
    done = trace_bad = path_bad = 0
    stuck: list[Any] = []  # 连着没有得到回应的回答
    replied = False

    def give_back() -> None:
        """一次回应都没有，是服务的问题，不占这几条的重试次数。"""
        if not replied:
            col("scores").update_many({"snapshot_id": {"$in": stuck}, "rule_version": RULE_VERSION,
                                       "llm_down": False, "tries": {"$gt": 0}}, {"$inc": {"tries": -1}})

    pairs = list(valid_snapshots(query))
    for s, q in pairs:
        layer = (q or {}).get("intent_layer")
        if (prev := scored.get(s["_id"])) and prev.get("intent_layer") != layer:
            relayer(prev, layer)
    todo = [(s, q) for s, q in pairs
            if needs_scoring(s, scored.get(s["_id"]), key, marks)
            and (s.get("question_set_version"), s.get("collect_round") or 1) not in asking]
    for i, (snap, question) in enumerate(todo):
        if tick:
            try:
                tick(i, len(todo))
            except JobStopped:  # 模型卡住时，人会取消了再点，来回几次不能把机会用完
                give_back()
                raise
        failures, replies = service_failures(), service_replies()
        try:
            with usage.about("score", product_id):
                score_and_store(snap, brand_word, fact_entries, brand_match=brand_match,
                                intent_layer=(question or {}).get("intent_layer"))
            done += 1
        except TraceabilityError:
            trace_bad += 1
        except ValueError:
            path_bad += 1
        answered = service_replies() > replies
        if service_failures() != failures:
            stuck.append(snap["_id"])
            replied = replied or answered
        elif answered:  # 没提到品牌的回答不问模型，看不出服务好没好
            stuck, replied = [], False
        if len(stuck) >= STOP_AFTER:
            give_back()
            raise ModelDown(usage.blocked() or f"模型服务没有回应（连续 {STOP_AFTER} 条回答都连不上或超时）")
    if tick:
        tick(len(todo), len(todo))
    return {"scored": done, "trace_invalid": trace_bad, "path_rejected": path_bad}


def run_pipeline(version: str = "formal", platform: str = "doubao",
                 do_collect: bool = True, do_score: bool = True, do_diagnose: bool = True,
                 do_report: bool = True, headless: bool = False, make_pdf: bool = False,
                 include_sample: bool = False, brand: str | None = None, language: str | None = None,
                 *, product_id: str, collect_round: int | None = None,
                 scope: str = "standard", repeats: int = DEFAULT_REPEATS,
                 eval_run_id: str | None = None,
                 collect_failures: list[dict[str, Any]] | None = None,
                 tick: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """固定 DAG 一次运行；eval_runs 记录 chain/状态/采集失败（每运行一文档）。

    不指定轮次时：要采集就新开一轮，不采集就处理最新一轮。诊断和报表只看这一轮。
    brand 缺省取产品名；产品不存在时直接报错。
    网页发起的运行由执行进程先采完，再带着 eval_run_id 和采集失败清单来做后面几步。
    """
    if version == "candidate":
        raise ValueError("candidate 是备选题池，确认后进入 formal 才能运行")
    brand = brand or product_name(product_id)
    if collect_round is None:
        collect_round = (next_round(version, platform, product_id) if do_collect
                         else latest_round(version, platform, product_id, include_sample) or 1)
    steps = {"collect": do_collect, "score": do_score, "diagnose": do_diagnose, "report": do_report}
    eval_run_id = eval_run_id or start_eval_run(product_id, version, platform, scope=scope, collect_round=collect_round,
                                                chain=[k for k, on in steps.items() if on], repeats=repeats)["eval_run_id"]
    summary: dict[str, Any] = {"eval_run_id": eval_run_id, "version": version,
                               "platform": platform, "product_id": product_id,
                               "collect_round": collect_round}
    collect_failures = collect_failures or []
    try:
        # 1. 基线题集入库（幂等；仅基线产品，其它产品用 AI 生成/导入→标准库）
        if product_id == BASELINE_PRODUCT_ID:
            summary["seed"] = seed_question_set(product_id=product_id)

        # 2. 采集（⚠️ 网页通道未验证：需登录 + 选择器实测）
        if do_collect:
            stage_eval_run(eval_run_id, "collect")
            results = collect_now(version, platform, collect_round=collect_round, headless=headless,
                                  scope=scope, product_id=product_id, repeats=repeats)
            collect_failures = [{"question_id": r["question_id"], "repeat": r.get("repeat"), "error": r.get("error", "")}
                                for r in results if not r["ok"]]
            summary["collect"] = {"ok": sum(1 for r in results if r["ok"]), "total": len(results)}

        # 3. 规则打分（r4）
        if do_score:
            stage_eval_run(eval_run_id, "score")
            summary["score"] = _score_step(version, platform, product_id, tick=tick, own=collect_round)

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
            summary["report"] = generate_report(version, platform, language=language, brand_name=brand,
                                                include_sample=include_sample, make_pdf=make_pdf,
                                                product_id=product_id, collect_round=collect_round)
        score_summary = summary.get("score") or {}
        score_issues = sum(score_summary.get(key, 0) for key in ("trace_invalid", "path_rejected"))
        final_status = "partial_failed" if collect_failures or score_issues else "finished"
        finish_eval_run(eval_run_id, final_status, collect_failures=collect_failures,
                        score_summary=score_summary or None)
        summary["status"] = final_status
    except JobStopped:  # 取消时已经记好；由别的进程接手的，也由它来记
        raise
    except Exception as exc:  # noqa: BLE001
        finish_eval_run(eval_run_id, "failed", collect_failures=collect_failures,
                        score_summary=summary.get("score") or None, error=format_exc(exc))
        raise
    return summary