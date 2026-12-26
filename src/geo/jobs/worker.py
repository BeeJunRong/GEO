"""执行采集任务：领一条、问一条、存一条，问完打分、出报表。重新打分、复测对比、写稿、发布到客户账号、读留言和给评论分类也在这里做。网页服务只建任务。

可以同时开几个进程；进程中途没了，重新启动就接着问。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext, suppress
from functools import partial
from typing import Any, ContextManager, Iterator

from pymongo.errors import PyMongoError

from ..collector import api_engines, doubao, manual
from ..collector.answers import save_answer
from ..collector.platforms import PLATFORMS, WEB, channel_of
from .. import notify, replies
from ..content import generator as drafts
from ..content import recipes
from ..db import col
from ..publish import links, sender
from ..publish import tasks as publish_tasks
from ..runs.trace import finish_eval_run
from ..scoring.persist import carry_over
from ..scoring.r4 import RULE_VERSION
from ..utils.product_match import ProductNotFound, brand_config
from ..utils.snapshots import latest_round
from ..utils.soft_delete import live
from . import cost, machines, quota, schedule, store
from .estimate import estimate
from .store import ACTIVE, JobError, JobStopped

RENEW_EVERY_S = 30
IDLE_S = 5


@contextmanager
def heartbeat() -> Iterator[str]:
    """给自己起个名字，并在后台不断续租。进程没了就不再续，任务会被别的进程接手。"""
    worker = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
    stop = threading.Event()

    def beat() -> None:
        while True:
            try:
                store.renew(worker)
            except Exception as exc:  # noqa: BLE001  # 数据库暂时连不上，下次再续
                print(f"[worker] 续租失败: {type(exc).__name__}")
            if stop.wait(RENEW_EVERY_S):
                return

    t = threading.Thread(target=beat, daemon=True)
    t.start()
    try:
        yield worker
    finally:
        stop.set()
        t.join()


@contextmanager
def _replies_beside() -> Iterator[None]:
    """读留言、分类、自动回复和定时计划单独一条线：打一轮分要几十分钟，有安全问题的评论不能跟着等。"""
    stop = threading.Event()

    def go() -> None:
        while not stop.wait(0 if replies.work_once() else IDLE_S):
            schedule.tick()

    t = threading.Thread(target=go, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join()


def _open(job: dict[str, Any], no_tty: bool) -> ContextManager[Any]:
    """得到提问函数。网页通道在这里打开浏览器并登录，整个任务只开一次。"""
    platform = job["platform"]
    if job.get("manual"):
        return nullcontext(lambda task: manual.to_answer(task, job["confirmed_by"]))
    if channel_of(platform) == WEB:
        return doubao.open_session(headless=job["headless"], no_tty=no_tty)
    api_engines.api_key(platform)  # 没有密钥就不用开始
    return nullcontext(lambda task: api_engines.ask(platform, task["text"]))


def _reserve(job: dict[str, Any]) -> str | None:
    """提问前检查限额并占用一次。可以问返回 None，否则返回原因。"""
    platform, job_id = job["platform"], job["job_id"]
    if job.get("manual"):  # 人已经问过了，不占次数
        return None if store.begin_ask(job_id, 1, count=0) else "stopped"
    if stop := quota.over_cost(job) or quota.take(platform, job["product_id"]):
        return stop
    if store.begin_ask(job_id, quota.round_limit(platform) - quota.asked_before(job)):
        return None
    quota.give_back(platform, job["product_id"])
    return "round" if store.get_job(job_id)["status"] in ACTIVE else "stopped"


def saved_before(job: dict[str, Any], task: dict[str, Any]) -> bool:
    """上次回答已经存下，只差记完成：记上，不再问一遍。"""
    saved = col("eval_snapshots").find_one({"task_id": task["task_id"]})
    if saved:
        store.complete_task(task, saved, cost.cost_of(job["platform"], saved.get("usage") or {}))
    return bool(saved)


def reserve_or_stop(job: dict[str, Any], task: dict[str, Any], worker: str) -> bool:
    """占一次提问。占不到就把这一条放回去，任务该停的停。"""
    if not (stop := _reserve(job)):
        return True
    store.release_task(task, worker)
    if stop == "round":
        store.fail_rest(job["job_id"], "round_limit")
    elif stop != "stopped":
        store.pause(job["job_id"], stop)
    return False


def keep(job: dict[str, Any], task: dict[str, Any], ans: Any) -> None:
    """存下回答，记完成。"""
    platform = job["platform"]
    snap = save_answer(task, ans, platform, task["collect_round"], task["repeat_idx"], task["task_id"])
    if ans.raw and snap["raw_answer_full"] == ans.text:  # 别的进程先存了回答时，原始返回也以它的为准
        col("collect_raw").update_one({"_id": task["task_id"]}, {"$set": {
            "product_id": job["product_id"], "raw": json.dumps(ans.raw, ensure_ascii=False)}}, upsert=True)
    store.complete_task(task, snap, cost.cost_of(platform, ans.usage))
    print(f"[OK] {task['task_id']}")


def not_asked(job: dict[str, Any], task: dict[str, Any], worker: str, exc: Exception, elapsed_s: float) -> bool:
    """没采到。返回 False 表示整个任务先停下。"""
    print(f"[FAIL] {task['task_id']}: {exc}")
    usage = getattr(exc, "usage", {})
    fails = store.fail_task(task, worker, str(exc)[:200], elapsed_s, usage, cost.cost_of(job["platform"], usage))
    if job.get("manual"):  # 存不下的这一条记成没采到，接着存别的
        return True
    kind = getattr(exc, "pause", None) or ("failures" if fails >= doubao.MAX_CONSECUTIVE_FAILS else None)
    if kind:
        store.pause(job["job_id"], kind, detail=str(exc)[:200])
    return kind is None


def _do_task(job: dict[str, Any], task: dict[str, Any], ask: Any, worker: str) -> bool:
    """问一条。返回 False 表示这个任务先停下。"""
    platform = job["platform"]
    if saved_before(job, task):
        return True
    if channel_of(platform) == WEB and not job.get("manual"):
        gap = max(4.0, quota.web_gap(platform))
        doubao._human_pause(gap, gap + 5)
    if not reserve_or_stop(job, task, worker):
        return False
    t0 = time.monotonic()
    try:
        keep(job, task, ask(task))
    except ProductNotFound:  # 品牌删了，不是这道题的问题：放回去，跟着整个任务一起取消
        store.release_task(task, worker)
        raise
    except PyMongoError:
        raise  # 数据库断了，等租约过期，重新问
    except Exception as exc:  # noqa: BLE001
        return not_asked(job, task, worker, exc, round(time.monotonic() - t0, 2))
    return True


def _collect(job: dict[str, Any], worker: str, no_tty: bool) -> None:
    opened = False
    try:
        brand_config(job["product_id"])  # 产品已经删了就别打开浏览器
        with _open(job, no_tty) as ask:
            opened = True
            while (task := store.claim_task(job["job_id"], worker)) and _do_task(job, task, ask, worker):
                pass
    except ProductNotFound:  # 记成取消：品牌恢复以后，这一轮不会被当成采完了
        with suppress(JobError):  # 刚好有人先取消了
            store.cancel(job["job_id"], None, "品牌已经被删除")
    except Exception as exc:  # noqa: BLE001
        if opened or isinstance(exc, PyMongoError):
            raise
        store.pause(job["job_id"], getattr(exc, "pause", None) or "login", detail=str(exc)[:200])


def _fail(job: dict[str, Any], error: str, failures: list[dict[str, Any]] | None = None) -> None:
    if job["eval_run_id"]:
        finish_eval_run(job["eval_run_id"], "failed", collect_failures=failures, error=error)
    store.finish(job["job_id"], error=error)


def _score(job: dict[str, Any], worker: str, failures: list[dict[str, Any]]) -> None:
    """打分，再诊断、出报表，或者和基线轮对比。"""
    version, platform, tick = job["question_set_version"], job["platform"], partial(store.scored, job["job_id"], worker)
    if job.get("kind") == "retest":
        from ..scheduler.retest import score_and_compare
        score_and_compare(version, platform, job["collect_round"], product_id=job["product_id"], tick=tick, **job["params"])
        return
    from ..pipeline.run import run_pipeline
    asked = {} if job.get("kind") else {"scope": job["scope"], "repeats": job["repeats"], "collect_failures": failures}
    run_pipeline(version, platform, do_collect=False, product_id=job["product_id"], collect_round=job["collect_round"],
                 eval_run_id=job["eval_run_id"], tick=tick, **asked, **job.get("params", {}))


def _finish(job_id: str, worker: str) -> bool:
    """全部问完后收尾：打分、诊断、出报表。返回是否做了收尾。"""
    job = store.claim_finish(job_id, worker)
    if not job:
        return False
    failures = [{"question_id": t["question_id"], "repeat": t["repeat_idx"], "error": t.get("error", "")}
                for t in col("collect_tasks").find({"job_id": job_id, "status": "failed"}).sort("seq", 1)]
    kind = job.get("kind")
    if not kind and len(failures) == job["total"]:
        _fail(job, "一条回答都没有采到", failures)
        return True
    if job["pipeline"]:
        from ..pipeline.run import ModelDown
        try:
            _score(job, worker, failures)
        except JobStopped:
            return True
        except ModelDown as exc:
            again = "再点一次「对比最近两轮」" if kind == "retest" else "到「报告 › 诊断报告」点「重新打分并出报表」"
            store.finish(job_id, error=f"{exc}，打分停在半路。回答和打好的分都留着，模型恢复后{again}")
            return True
        except Exception as exc:  # noqa: BLE001  # 详情已写 eval_runs.error
            if kind and isinstance(exc, ProductNotFound):
                store.cancel(job_id, None, "品牌已经被删除")
                return True
            what = "打分或对比失败" if kind == "retest" else "打分或出报表失败" if kind else "回答已采到，但打分或出报表失败"
            store.finish(job_id, error=f"{what}（{type(exc).__name__}）")
            return True
    store.finish(job_id)
    if job["pipeline"] and not kind:
        notify.after_round(job)
    return True


def run_job(job: dict[str, Any], worker: str, no_tty: bool = True) -> bool:
    """推进一个任务，返回有没有做事。"""
    job_id, platform = job["job_id"], job["platform"]
    worked = False
    if store.has_claimable(job_id):
        web = channel_of(platform) == WEB and not job.get("manual")
        if web and machines.serving(platform) and col("products").find_one(live({"product_id": job["product_id"]})):
            return False  # 由采集机去问（remote.py），问完了再来打分
        if web and not store.hold_browser(platform, worker):
            return False  # 浏览器正在被另一个进程用
        try:
            _collect(job, worker, no_tty)
        finally:
            if web:
                store.release_browser(platform, worker)
        worked = True
    return _finish(job_id, worker) or worked


def work_once(worker: str) -> bool:
    """先写一篇排队的稿，再按确认的先后，推进第一个能做的任务。一样做一件，谁也不会一直等。"""
    wrote = drafts.work_once(worker) or recipes.work_once(worker)
    jobs = col("collect_jobs").find({"status": {"$in": ACTIVE}}).sort("confirmed_at", 1)
    return any(run_job(job, worker) for job in jobs) or wrote


def run_forever() -> None:
    for platform in PLATFORMS:
        cost.price(platform)  # 价格填错了，启动时就报出来
    cost.round_cap(), cost.month_cap()
    store.ensure_indexes()
    publish_tasks.ensure_indexes()
    if n := carry_over():
        print(f"[worker] {n} 条旧版规则的分数已换算成 {RULE_VERSION}，没有调用模型")
    while True:
        try:
            with heartbeat() as worker, _replies_beside():
                print(f"[worker] 已启动 {worker}")
                while True:
                    sent = sender.publish_once(worker)  # 先发布：打一轮分可能要几十分钟
                    if not work_once(worker) and not sent:
                        links.check_one()  # 闲着才查，一次一条，查完照样歇，不连着敲客户的网站
                        time.sleep(IDLE_S)
        except Exception as exc:  # noqa: BLE001  # 一次出错不能让整个进程退出
            # 换个名字重来：刚才领到一半的没人再续租，过期后会重新领
            print(f"[worker] 出错，稍后重试: {type(exc).__name__}: {str(exc)[:200]}")
            time.sleep(IDLE_S)


def typed_yes(prompt: str) -> bool:
    """网页请求不在主线程里：不能停下来等人在服务器的终端上输入。"""
    return (threading.current_thread() is threading.main_thread() and sys.stdin.isatty()
            and input(prompt).strip().lower() == "y")


def _print_estimate(est: dict[str, Any]) -> None:
    money = "未知" if est["cost"] is None else f"{est['cost']} 元"
    print(f"{est['platform_label']}：{est['questions']} 题 × {est['repeats']} 次 = {est['total']} 次提问，"
          f"预计 {est['duration_s'] // 60 + 1} 分钟，费用{money}，"
          f"今天还能问 {est['remaining']['day']} 次，本月 {est['remaining']['month']} 次")
    for line in est["notes"]:
        print(f"  · {line}")


def collect_now(version: str, platform: str, *, product_id: str, collect_round: int | None = None,
                scope: str = "standard", repeats: int = doubao.DEFAULT_REPEATS, headless: bool = False,
                only_question_id: str | None = None, no_tty: bool | None = None,
                confirmed: bool = False) -> list[dict[str, Any]]:
    """命令行用：建任务、确认，并在当前进程里跑完。和网页发起的走同一张表、同一套限额。

    只采单题、又没指定轮次时，补进最新一轮，避免一道题独占一轮。
    """
    brand_config(product_id)
    if only_question_id and collect_round is None:
        collect_round = latest_round(version, platform, product_id)
    job = store.create_draft(version, platform, product_id=product_id, scope=scope, repeats=repeats,
                             collect_round=collect_round, only_question_id=only_question_id)
    est = estimate(job)
    if est["problems"]:
        raise JobError("；".join(est["problems"]))
    _print_estimate(est)
    if not confirmed and not typed_yes("输入 y 开始采集："):
        raise JobError("没有确认，不采集")
    job_id = store.confirm(job["job_id"], {"username": "命令行"}, pipeline=False, headless=headless)["job_id"]
    interactive = sys.stdin.isatty() if no_tty is None else not no_tty
    with heartbeat() as worker:
        while (job := store.get_job(job_id))["status"] in ACTIVE:
            if not run_job(job, worker, no_tty=not interactive):
                time.sleep(IDLE_S)
    if job["status"] == "paused":
        print(f"已暂停：{store.PAUSE_REASONS[job['pause_kind']]}。可以在「监测 › 采集」点继续")
    return [{"question_id": t["question_id"], "repeat": t["repeat_idx"], "ok": t["status"] == "done",
             "snapshot_id": t.get("snapshot_id"), "error": t.get("error") or "not_asked"}
            for t in col("collect_tasks").find({"job_id": job_id}).sort("seq", 1)]
