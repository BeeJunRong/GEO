"""采集任务表。一次运行是一个 collect_jobs，每次提问是一个 collect_tasks。
重新打分、复测对比也是一个 collect_jobs，有 kind，没有 collect_tasks，只做打分和后面几步。
手动导入（collector/manual.py）带 manual 标记：回答已经填在 collect_tasks 里，只要存下来，不提问。

任务状态：pending 待确认 → queued 排队 → running 执行 → done 完成 / paused 暂停 / failed 失败 / cancelled 取消。
提问状态：queued → running → done / failed / cancelled。

多个执行进程靠两条保证不重不漏：
- 领取是一次原子更新，条件里带着状态，同一条不会被两个进程领到；
- 领取带租约，进程活着时不断续期。进程没了，租约过期，别的进程可以重新领。
"""
from __future__ import annotations

import random
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..alerts import send_alert
from ..collector.platforms import DEFAULT_REPEATS, channel_of, platform_label
from ..db import col
from ..runs.trace import finish_eval_run, start_eval_run
from ..utils.snapshots import MANUAL, ensure_snapshot_indexes, is_brand_question, next_repeat_idx, next_round, strategy_of
from ..utils.soft_delete import audit, live
from . import quota

USAGE = ("input_tokens", "output_tokens", "search_count", "captcha")
ACTIVE = ("queued", "running")  # 执行进程会去做的
OPEN = (*ACTIVE, "paused")      # 还没结束的，同一品牌同一平台只能有一个
LEASE = timedelta(minutes=2)
DRAFT_TTL = timedelta(hours=1)  # 看了预估没确认的，过期作废
SCOPES = ("standard", "quick", "no_brand", "priority")  # 全部问题、每个意图层随机抽几题、不含品牌名的问题、重点题（固定题和对照题）
QUICK_K = 2                     # 快速范围：每个意图层随机抽几题

SCORING = {"rescore": "重新打分", "retest": "复测对比", None: "采集后的打分"}  # kind -> 叫什么。采集任务没有 kind

PAUSE_REASONS = {
    "manual": "已手动暂停",
    "quota_day": "今天的提问次数用完了，明天（北京时间）可以继续",
    "quota_month": "这个月的提问次数用完了，下个月可以继续，或者请管理员调高月额度",
    "cost_round": "这一轮的费用到了上限",
    "cost_month": "这个月的费用到了上限",
    "failures": "连续失败次数太多",
    "captcha": "验证码没有人处理",
    "rate_limited": "平台提示请求太频繁",
    "auth": "接口密钥没有配置、不正确，或者账户余额不足",
    "login": "浏览器打不开，或者没有登录",
}


ERRORS = {
    "timeout": "等太久，没有回答", "empty_answer": "返回的内容是空的，没有回答", "no_api_key": "没有填接口密钥", "round_limit": "单轮次数用完了，没有问",
    "not_filled": "没有填", "bad_json": "返回的内容读不懂", "bad_response": "返回的内容读不懂", "rate_limited": "平台提示请求太频繁"}


def reason_of(error: str | None) -> str:
    """没采到的原因，写成人看得懂的话。不认识的照原样给代号。"""
    if not error:
        return ""
    if error.startswith("unfinished_"):
        return "回答没有说完，或者被平台拦下"
    return ERRORS.get(error) or (f"平台返回错误（{error}）" if error.startswith("http_") else f"网络不通（{error}）" if error.startswith("network_") else error)


class JobError(ValueError):
    """现在不能这么做，说明写给操作的人看。接口层统一转 409。"""


class JobStopped(Exception):
    """正在打分的任务被取消了，或者已经由别的进程接手，不要再往下做。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_indexes() -> None:
    col("collect_tasks").create_index([("job_id", 1), ("question_id", 1), ("repeat_idx", 1)], unique=True)
    col("collect_tasks").create_index("lease_owner", sparse=True)
    col("collect_tasks").create_index("finished_at")
    col("collect_jobs").create_index("open_key", unique=True, sparse=True)
    col("collect_jobs").create_index("score_key", unique=True, sparse=True)
    col("collect_jobs").create_index("expires_at", expireAfterSeconds=0)
    col("eval_snapshots").create_index("task_id", unique=True, sparse=True)
    col("content_drafts").create_index("open_key", unique=True, sparse=True)
    ensure_snapshot_indexes()


# ---- 建任务、确认 ----
def _pick_questions(version: str, product_id: str, scope: str, only: str | None) -> list[dict[str, Any]]:
    qs = list(col("questions").find(live({"question_set_version": version, "frozen": True,
                                          "product_id": product_id})))
    if scope == "priority":
        qs = [q for q in qs if q.get("is_fixed") or (q.get("is_control") and not is_brand_question(q))]
    if scope == "quick":
        by_layer: dict[str, list] = defaultdict(list)
        for q in qs:
            by_layer[q.get("intent_layer") or ""].append(q)  # 待分类的单独算一类
        qs = [q for layer in sorted(by_layer)
              for q in random.sample(by_layer[layer], min(QUICK_K, len(by_layer[layer])))]
    if scope == "no_brand":
        qs = [q for q in qs if not is_brand_question(q)]
    return [{"question_id": q["question_id"], "text": q["text"], "strategy": strategy_of(q)} for q in qs  # 定下来以后，题库再改也不影响这一轮
            if only in (None, q["question_id"])]


def create_draft(version: str, platform: str, *, product_id: str, scope: str = "standard", repeats: int = DEFAULT_REPEATS,
                 collect_round: int | None = None, only_question_id: str | None = None) -> dict[str, Any]:
    """待确认的任务。问句在这时就选定，确认的和看到的是同一批。"""
    ensure_indexes()
    if collect_round and col("eval_snapshots").find_one({"question_set_version": version, "platform": platform, "product_id": product_id,
                                                         "collect_round": collect_round, "collect_method": MANUAL}):
        raise JobError(f"第 {collect_round} 轮是人工录入的，不能往里补采，请换一轮")
    questions = _pick_questions(version, product_id, scope, only_question_id)
    job = {
        "job_id": f"cj-{uuid.uuid4().hex[:10]}", "status": "pending", "product_id": product_id,
        "question_set_version": version, "platform": platform, "scope": scope, "repeats": repeats,
        "collect_round": collect_round, "questions": questions, "total": len(questions) * repeats,
        "asked": 0, "failed_asks": 0, "consecutive_failures": 0,
        "created_at": _now(), "expires_at": _now() + DRAFT_TTL,
    }
    col("collect_jobs").insert_one(job)
    return job


def get_job(job_id: str) -> dict[str, Any]:
    job = col("collect_jobs").find_one({"job_id": job_id})
    if not job:
        raise JobError("任务不存在，或者预估已经过期，请重新看一次预估")
    return job


def open_job(product_id: str, platform: str) -> dict[str, Any] | None:
    return col("collect_jobs").find_one({"open_key": f"{product_id}:{platform}"})


def _new_round(job: dict[str, Any]) -> int:
    """新一轮的编号。没采到回答的任务也算占用，免得它晚到的回答混进下一轮。"""
    q = {k: job[k] for k in ("question_set_version", "platform", "product_id")}
    used = [j["collect_round"] or 0 for j in col("collect_jobs").find(q, {"collect_round": 1})]
    return max([next_round(job["question_set_version"], job["platform"], job["product_id"])]
               + [n + 1 for n in used])


def confirm(job_id: str, actor: dict[str, Any] | None, pipeline: bool = True,
            headless: bool = False, answers: dict[tuple[str, int], dict[str, Any]] | None = None,
            rev: int | None = None) -> dict[str, Any]:
    """待确认 → 排队。先占名额，再写好全部提问，最后改状态：执行进程不会看到写了一半的任务。

    answers：手动导入时填好的回答 {(题, 第几次): 回答}，没填的直接记成没采到。rev 是检查过的那一版，之后改过就不算。
    """
    job = get_job(job_id)
    version, platform, product_id = job["question_set_version"], job["platform"], job["product_id"]
    rnd = job["collect_round"] or _new_round(job)
    try:
        first = col("collect_jobs").update_one(
            {"job_id": job_id, "status": "pending", "open_key": None, "rev": rev},
            {"$set": {"open_key": f"{product_id}:{platform}", "collect_round": rnd,
                      "expires_at": _now() + timedelta(minutes=5)}}).modified_count  # 万一这时进程没了，名额会自动空出来
    except DuplicateKeyError:
        raise JobError(f"{platform_label(platform)}已经有一个采集任务没结束，请先等它完成，或者取消它") from None
    if not first:
        raise JobError("这次预估已经确认过了")
    n, repeats = len(job["questions"]), job["repeats"]
    rows = []
    for i, q in enumerate(job["questions"]):
        start = next_repeat_idx(q["question_id"], version, platform, rnd, product_id,
                                collect_path=channel_of(platform))
        # seq：先把所有题问一遍，再从头问第二遍，同一题的两次提问隔开时间
        rows += [{**q, "task_id": f"{job_id}:{q['question_id']}:{start + k}", "job_id": job_id,
                  "platform": platform, "product_id": product_id, "question_set_version": version,
                  "collect_round": rnd, "repeat_idx": start + k, "seq": k * n + i, "status": "queued"}
                 for k in range(repeats)]
    for row in rows if answers else []:
        got = answers.get((row["question_id"], row["repeat_idx"]))
        row |= {"manual": True, **({"answer": got} if got else {"status": "failed", "error": "not_filled"})}
    col("collect_tasks").insert_many(rows)
    run_id = start_eval_run(product_id, version, platform, scope=job["scope"], collect_round=rnd,
                            repeats=repeats)["eval_run_id"] if pipeline else None
    col("collect_jobs").update_one({"job_id": job_id}, {
        "$set": {"status": "queued", "pipeline": pipeline, "headless": headless, "eval_run_id": run_id,
                 "confirmed_at": _now(), "confirmed_by": (actor or {}).get("username")},
        "$unset": {"expires_at": "", "rows": "", "notes": ""}})  # 填的内容已经在提问里了
    if answers:
        audit("answers_imported", actor=actor, target=job_id,
              detail={"platform": platform, "round": rnd, "total": job["total"], "filled": len(answers)})
    else:
        audit("collect_start", actor=actor, target=job_id, detail={"platform": platform, "total": job["total"]})
    return get_job(job_id)


# ---- 只打分、不提问的任务 ----
def queue_scoring(kind: str, version: str, platform: str, actor: dict[str, Any] | None, *, product_id: str,
                  collect_round: int, **params: Any) -> dict[str, Any]:
    """排一个重新打分（rescore）或复测对比（retest）。不提问，所以没有预估和确认，也不占提问次数。

    同一品牌同一平台同时只能有一个在打分，靠 score_key；采集任务收尾时也要先占到它（claim_finish）。
    采集还在提问时不冲突：没采完的那一轮不会拿来打。
    """
    ensure_indexes()
    job_id = f"cj-{uuid.uuid4().hex[:10]}"
    try:
        col("collect_jobs").insert_one({
            "job_id": job_id, "kind": kind, "status": "pending", "score_key": f"{product_id}:{platform}",
            "product_id": product_id, "question_set_version": version, "platform": platform,
            "collect_round": collect_round, "params": params, "pipeline": True, "eval_run_id": None,
            "total": 0, "asked": 0, "failed_asks": 0,
            "created_at": _now(), "expires_at": _now() + timedelta(minutes=5)})  # 万一这时进程没了，名额会自动空出来
    except DuplicateKeyError:
        other = col("collect_jobs").find_one({"score_key": f"{product_id}:{platform}"}) or {}
        raise JobError(f"{platform_label(platform)}的{SCORING[other.get('kind')]}还没做完，做完会自动显示结果，不用再点") from None
    run_id = start_eval_run(product_id, version, platform, collect_round=collect_round,
                            chain=["score", "diagnose", "report"])["eval_run_id"] if kind == "rescore" else None
    col("collect_jobs").update_one({"job_id": job_id}, {
        "$set": {"status": "queued", "eval_run_id": run_id, "confirmed_at": _now(),
                 "confirmed_by": (actor or {}).get("username")},
        "$unset": {"expires_at": ""}})
    return get_job(job_id)


def scored(job_id: str, worker: str, done: int, total: int) -> None:
    """记打分进度。这个任务已经不归自己做时抛 JobStopped。"""
    if not col("collect_jobs").update_one({"job_id": job_id, "status": "running", "lease_owner": worker},
                                          {"$set": {"score_done": done, "score_total": total}}).matched_count:
        raise JobStopped


# ---- 执行进程用 ----
def _claimable() -> dict[str, Any]:
    return {"$or": [{"status": "queued"}, {"status": "running", "lease_until": {"$lt": _now()}}]}


def has_claimable(job_id: str) -> bool:
    return col("collect_tasks").find_one({"job_id": job_id, **_claimable()}) is not None


def claim_task(job_id: str, worker: str) -> dict[str, Any] | None:
    return col("collect_tasks").find_one_and_update(
        {"job_id": job_id, **_claimable()},
        {"$set": {"status": "running", "lease_owner": worker, "lease_until": _now() + LEASE}},
        sort=[("seq", 1)], return_document=ReturnDocument.AFTER)


def _mine(task: dict[str, Any], worker: str) -> dict[str, Any]:
    return {"task_id": task["task_id"], "status": "running", "lease_owner": worker}


def release_task(task: dict[str, Any], worker: str) -> None:
    """领了但没有问，放回去。"""
    col("collect_tasks").update_one(_mine(task, worker), {"$set": {"status": "queued"},
                                                          "$unset": {"lease_owner": "", "lease_until": ""}})


def begin_ask(job_id: str, limit: int, count: int = 1) -> bool:
    """记一次提问。任务已被暂停、取消，或者单轮次数用完时返回 False。人工录入的 count 是 0：没有提问，只记开始。"""
    return col("collect_jobs").update_one(
        {"job_id": job_id, "status": {"$in": ACTIVE}, "asked": {"$lt": limit}},
        {"$inc": {"asked": count}, "$set": {"status": "running"}, "$min": {"started_at": _now()}}).matched_count == 1


def _count(job_id: str, change: dict[str, Any]) -> int:
    """更新任务上的计数，返回连续失败了几次。"""
    job = col("collect_jobs").find_one_and_update({"job_id": job_id}, change, return_document=ReturnDocument.AFTER)
    if job["status"] not in ACTIVE:  # 正在问的时候被暂停或取消，这条的结果补进日志
        col("collect_jobs").update_one({"job_id": job_id}, {"$set": {"log": summary(job)}})
    return job["consecutive_failures"]


def _spend(usage: dict[str, Any], cost: float | None, elapsed_s: float) -> dict[str, float]:
    """这次提问花掉的。只累加不覆盖：同一条可能失败过又重新问，每次都要算。"""
    inc = {f"usage.{k}": v for k, v in usage.items() if v}
    return {**inc, "elapsed_s": elapsed_s, **({} if cost is None else {"cost": cost})}


def complete_task(task: dict[str, Any], snap: dict[str, Any], cost: float | None) -> None:
    """记完成。不看租约是谁的：回答已经存下了，这一条就是完成了。"""
    col("collect_tasks").update_one(
        {"task_id": task["task_id"], "status": {"$ne": "done"}},
        {"$set": {"status": "done", "snapshot_id": snap["_id"], "finished_at": _now(),
                  **({"cost": None} if cost is None else {})},
         "$inc": _spend(snap.get("usage") or {}, cost, snap.get("latency_s") or 0),
         "$unset": {"lease_owner": "", "lease_until": "", "error": "", "answer": ""}})
    _count(task["job_id"], {"$set": {"consecutive_failures": 0}})


def fail_task(task: dict[str, Any], worker: str, error: str, elapsed_s: float,
              usage: dict[str, Any] | None = None, cost: float | None = None) -> int:
    """记失败，返回连续失败了几次。租约已经被别人接手时，以别人的结果为准。"""
    col("collect_tasks").update_one(_mine(task, worker), {
        "$set": {"status": "failed", "error": error, "finished_at": _now()},
        "$inc": _spend(usage or {}, cost, elapsed_s),
        "$unset": {"lease_owner": "", "lease_until": ""}})
    return _count(task["job_id"], {"$inc": {"failed_asks": 1, "consecutive_failures": 1}})


def fail_rest(job_id: str, error: str) -> None:
    """剩下的不问了，按失败记，让这一轮能收尾。"""
    col("collect_tasks").update_many({"job_id": job_id, "status": "queued"},
                                     {"$set": {"status": "failed", "error": error}})


def renew(worker: str) -> None:
    """续租，并报告执行进程还在。"""
    until = {"$set": {"lease_until": _now() + LEASE}}
    for name in ("collect_tasks", "collect_jobs", "collect_limits", "publish_tasks", "content_drafts"):
        col(name).update_many({"lease_owner": worker}, until)
    col("collect_limits").update_one({"_id": "worker"}, {"$set": {"at": _now()}}, upsert=True)


def worker_alive() -> bool:
    seen = col("collect_limits").find_one({"_id": "worker"})
    return bool(seen) and _now() - seen["at"].replace(tzinfo=timezone.utc) < LEASE


def hold_browser(platform: str, worker: str) -> bool:
    """一个网页账号同时只能有一个浏览器在用。"""
    key = {"_id": f"browser:{platform}"}
    col("collect_limits").update_one(key, {"$setOnInsert": {"lease_until": None}}, upsert=True)
    return col("collect_limits").update_one(
        {**key, "$or": [{"lease_until": None}, {"lease_until": {"$lt": _now()}}, {"lease_owner": worker}]},
        {"$set": {"lease_owner": worker, "lease_until": _now() + LEASE}}).matched_count == 1


def release_browser(platform: str, worker: str) -> None:
    col("collect_limits").update_one({"_id": f"browser:{platform}", "lease_owner": worker},
                                     {"$set": {"lease_until": None}, "$unset": {"lease_owner": ""}})


def claim_finish(job_id: str, worker: str) -> dict[str, Any] | None:
    """全部问完后，只让一个进程去收尾（打分、出报表）。同一品牌同一平台有别的任务在打分时，先等它。"""
    job = col("collect_jobs").find_one({"job_id": job_id})
    if not job or col("collect_tasks").find_one({"job_id": job_id, "status": {"$in": ACTIVE}}):
        return None
    lock = {"score_key": f"{job['product_id']}:{job['platform']}"} if job["pipeline"] else {}  # 只采集不打分的不用等
    try:
        return col("collect_jobs").find_one_and_update(
            {"job_id": job_id, "status": {"$in": ACTIVE},
             "$or": [{"lease_until": None}, {"lease_until": {"$lt": _now()}}]},
            {"$set": {"status": "running", "stage": "report", **lock,
                      "lease_owner": worker, "lease_until": _now() + LEASE}},
            return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        return None


# ---- 状态变化 ----
def summary(job: dict[str, Any]) -> dict[str, Any]:
    """进度和采集日志：实际次数、失败数、耗时、用量、验证码次数、费用。"""
    count: dict[str, int] = defaultdict(int)
    out: dict[str, Any] = {"asked": job["asked"], "failed_asks": job["failed_asks"], "elapsed_s": 0.0,
                           **dict.fromkeys(USAGE, 0)}
    costs = []
    for t in col("collect_tasks").find({"job_id": job["job_id"]},
                                       {"status": 1, "usage": 1, "cost": 1, "elapsed_s": 1}):
        count[t["status"]] += 1
        out["elapsed_s"] += t.get("elapsed_s") or 0
        for k in USAGE:
            out[k] += (t.get("usage") or {}).get(k) or 0
        if t["status"] == "done" or t.get("cost") is not None:
            costs.append(t.get("cost"))
    out["elapsed_s"] = round(out["elapsed_s"], 1)
    out["cost"] = round(sum(costs), 4) if costs and None not in costs else None  # 有一条不知道，合计就不知道
    return {**out, **{s: count[s] for s in ("done", "failed", "queued", "running")}}


def _close(job_id: str, allowed: tuple[str, ...], status: str, **fields: Any) -> dict[str, Any] | None:
    """改状态并写采集日志。状态已经被别人改掉时返回 None。"""
    upd: dict[str, Any] = {"$set": {"status": status, **fields}, "$unset": {"lease_owner": "", "lease_until": ""}}
    if status not in OPEN:
        upd["$set"]["ended_at"] = _now()
        upd["$unset"] |= {"open_key": "", "score_key": ""}
    job = col("collect_jobs").find_one_and_update({"job_id": job_id, "status": {"$in": allowed}}, upd,
                                                  return_document=ReturnDocument.AFTER)
    if job:
        col("collect_jobs").update_one({"job_id": job_id}, {"$set": {"log": summary(job)}})
    return job


def _alert(job: dict[str, Any], what: str) -> None:
    """告警按标题去重，标题里要有平台和任务编号，否则几个任务一起停时只发得出第一条。"""
    s = summary(job)
    detail = (f"已打分 {job.get('score_done', 0)}/{job.get('score_total', 0)}" if job.get("kind") else
              f"已采到 {s['done']}/{job['total']}，失败 {s['failed']}")
    send_alert("collect_failed", f"{platform_label(job['platform'])}{SCORING[job['kind']] if job.get('kind') else ''}任务 "
                                 f"{job['job_id']} {what}", detail)


def _all_asked(job: dict[str, Any]) -> bool:
    """问完了，正在打分，或者在等这个平台别的打分做完。"""
    return job.get("stage") == "report" or bool(job.get("pipeline")) and not col("collect_tasks").find_one(
        {"job_id": job["job_id"], "status": {"$in": ACTIVE}})


def pause(job_id: str, kind: str, actor: dict[str, Any] | None = None, detail: str = "") -> bool:
    """暂停。自动暂停（没有 actor）时发告警。"""
    job = get_job(job_id)
    if job.get("kind"):
        raise JobError(f"{SCORING[job['kind']]}不能暂停，可以取消，已经打好的分会留着")
    if job.get("manual"):
        raise JobError("手动导入不能暂停，可以取消")
    # 自动暂停（没有 actor）可能就出在最后一条上，那时要让它停
    if job.get("stage") == "report" or actor and job["status"] in ACTIVE and _all_asked(job):
        raise JobError("采集已经结束，正在打分和出报表，或者在等着打分，不能暂停")
    job = _close(job_id, ACTIVE, "paused", pause_kind=kind, pause_detail=detail, paused_at=_now(),
                 pauses=job.get("pauses", 0) + 1)
    if not job:
        return False
    audit("collect_pause", actor=actor, target=job_id, detail={"kind": kind, "detail": detail})
    if not actor:
        _alert(job, f"第 {job['pauses']} 次暂停：{PAUSE_REASONS[kind]}")  # 带上次数，继续后又停也能发出去
    return True


def resume(job_id: str, actor: dict[str, Any] | None) -> None:
    """继续。之前失败的也重新问。"""
    job = get_job(job_id)
    if job["status"] != "paused":
        raise JobError("这个任务没有暂停，不用继续")
    if blocked := quota.blocked(job):
        raise JobError(PAUSE_REASONS[blocked])
    # 先放回失败的，再改状态：反过来的话，执行进程可能以为已经全部问完
    again = col("collect_tasks").update_many({"job_id": job_id, "status": "failed"}, {"$set": {"status": "queued"}}).modified_count
    col("collect_jobs").update_one({"job_id": job_id, "status": "paused"},
                                   {"$set": {"status": "queued", "consecutive_failures": 0},
                                    "$unset": {"pause_kind": "", "pause_detail": "", "paused_at": ""}})
    audit("collect_resume", actor=actor, target=job_id, detail={"asked_again": again})


def cancel(job_id: str, actor: dict[str, Any] | None, reason: str | None = None) -> None:
    """取消。已经采到的回答、打好的分留着。reason：不是人点的取消，写明为什么。"""
    job = get_job(job_id)
    if not job.get("kind") and job["status"] in ACTIVE and _all_asked(job):  # 取消了的一轮会当成没采完
        raise JobError("采集已经结束，正在打分和出报表，或者在等着打分，不能取消")
    if not _close(job_id, OPEN, "cancelled", error=reason):
        raise JobError("这个任务已经结束了")
    col("collect_tasks").update_many({"job_id": job_id, "status": "queued"}, {"$set": {"status": "cancelled"}, "$unset": {"answer": ""}})
    if job.get("eval_run_id"):
        finish_eval_run(job["eval_run_id"], "cancelled", error=reason)
    audit("collect_cancel", actor=actor, target=job_id)


def finish(job_id: str, error: str | None = None) -> None:
    job = _close(job_id, ACTIVE, "failed" if error else "done", error=error)
    if job and error:
        _alert(job, f"失败：{error}")
