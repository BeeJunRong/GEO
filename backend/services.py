"""薄服务层：调用 src/geo（questions/pipeline/report），不含业务决策。"""
from __future__ import annotations

from typing import Any

from geo.collector.platforms import platform_label
from geo.db import col
from geo.jobs import store
from geo.jobs.estimate import estimate
from geo.questions.seed import seed_question_set
from geo.report.metrics import scopes_of
from geo.utils.product_match import BASELINE_PRODUCT_ID, product_name
from geo.utils.snapshots import finished_rounds


def list_questions(version: str) -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    docs = list(col("questions").find(live({"question_set_version": version}), {"_id": 0}))
    for d in docs:
        d["_id"] = str(d.get("_id"))
    return docs


def seed_questions(product_id: str = BASELINE_PRODUCT_ID) -> dict[str, Any]:
    return seed_question_set(product_id=product_id)


def estimate_run(version: str, platform: str, *, product_id: str, scope: str, repeats: int) -> dict[str, Any]:
    """建一个待确认的任务，返回预估。"""
    product_name(product_id)  # 产品不存在时当场报错
    return estimate(store.create_draft(version, platform, product_id=product_id, scope=scope, repeats=repeats))


def auto_platforms() -> list[dict[str, Any]]:
    """能自动采集的平台，和现在能不能用。只说缺什么，不说密钥的内容。"""
    from geo.collector import api_engines, doubao
    from geo.collector.platforms import API, AUTO, channel_of
    from geo.jobs import machines

    def why(p: str) -> str:
        if channel_of(p) == API:
            return "" if api_engines.has_key(p) else "没有填密钥"
        return "" if machines.serving(p) or doubao.has_browser() else "没有采集机"
    return [{"id": p, "label": platform_label(p), "why": why(p)} for p in AUTO]


def start_run(job_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """确认后排队，由执行进程（tools/run_worker.py）去采集、打分、诊断、出报表。"""
    if problems := estimate(store.get_job(job_id))["problems"]:  # 看完预估之后，次数可能已经被别人用掉
        raise store.JobError("；".join(problems))
    return job_view(store.confirm(job_id, user))


def job_view(job: dict[str, Any]) -> dict[str, Any]:
    """页面上一行任务：状态、进度和采集日志。"""
    log = job["log"] if job["status"] not in store.OPEN and "log" in job else store.summary(job)
    keys = ("job_id", "kind", "status", "stage", "platform", "scope", "repeats", "collect_round", "total", "error",
            "score_done", "score_total", "confirmed_by", "eval_run_id", "manual")
    times = ("confirmed_at", "started_at", "ended_at")
    return {**log, **{k: job.get(k) for k in keys}, "version": job["question_set_version"],
            "platform_label": platform_label(job["platform"]),
            "pause_reason": store.PAUSE_REASONS.get(job.get("pause_kind") or ""),
            **{k: str(job[k]) if job.get(k) else None for k in times}}


def list_jobs(product_id: str, limit: int = 8) -> list[dict[str, Any]]:
    """确认过的任务，新的在前。没结束的一定在里面。"""
    confirmed = {"product_id": product_id, "confirmed_at": {"$ne": None}}
    jobs = list(col("collect_jobs").find(confirmed).sort("confirmed_at", -1).limit(limit))
    seen = {j["job_id"] for j in jobs}
    jobs += [j for j in col("collect_jobs").find({**confirmed, "status": {"$in": store.OPEN}})
             if j["job_id"] not in seen]
    return [job_view(j) for j in jobs]


def with_scope(reports: list[dict[str, Any]], product_id: str) -> list[dict[str, Any]]:
    """写上每份报表那一轮问的是哪些题。首页只拿范围一样的几轮比，不然题不一样也会显示成变高变低。"""
    known: dict[tuple[str, str], dict[int, str]] = {}
    for d in reports:
        key = (d.get("question_set_version") or "formal", d.get("platform") or "")
        if key not in known:
            known[key] = scopes_of(*key, product_id)
        d["scope"] = "manual" if d.get("manual") else known[key].get(d.get("collect_round") or 1, "standard")
    return reports


def list_reports(product_id: str) -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    docs = list(col("report_runs").find(live({"product_id": product_id, "period": None}), {"_id": 0})
                .sort("created_at", -1))
    with_scope(docs, product_id)
    for d in docs:
        d["_id"] = str(d.get("_id"))
        if d.get("created_at"):
            d["created_at"] = str(d["created_at"])
    return docs


def make_report(version: str, platform: str = "doubao", language: str | None = None,
                brand: str | None = None, include_sample: bool = False,
                *, user: dict[str, Any], product_id: str) -> dict[str, Any]:
    """用已经采到的回答重新打分、诊断、出内部报表，不再提问。看最近采完的一轮。这里只排队，由执行进程去做。"""
    rounds = finished_rounds(version, platform, product_id)
    if not rounds:
        raise store.JobError("这个平台还没有采完的一轮，请先到「监测 › 采集」采集")
    return job_view(store.queue_scoring("rescore", version, platform, user, product_id=product_id, collect_round=rounds[-1],
                                        language=language, brand=brand, include_sample=include_sample))


def start_retest(version: str, platform: str, baseline: str, *, user: dict[str, Any], product_id: str) -> dict[str, Any]:
    """给最近采完的两轮补打分，再对比。这里只选好轮次、排队，由执行进程去做。"""
    from geo.scheduler.retest import pick_rounds
    cur, base = pick_rounds(version, platform, baseline, product_id=product_id)
    return job_view(store.queue_scoring("retest", version, platform, user, product_id=product_id, collect_round=cur, base=base))
