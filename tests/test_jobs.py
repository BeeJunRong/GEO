"""采集任务：中断后接着问、多个进程同时跑、暂停和继续、限额、浏览器会话。"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import count
from types import SimpleNamespace

import mongomock.collection
import pytest
from pymongo.errors import AutoReconnect

from geo import alerts
from geo.collector import api_engines, assist, doubao
from geo.collector.answers import Answer, CollectError
from geo.db import col
from geo.jobs import quota, store, worker
from geo.jobs.estimate import estimate
from geo.jobs.store import JobError
from geo.utils.snapshots import latest_round

PID = "p-jobs"
API = "deepseek_api"


class Killed(BaseException):
    """模拟进程被杀：谁都拦不住，任务停在做到一半的地方。"""


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """两道题、可以拨动的时间、假的提问函数。st.on_ask 可以换成别的行为。

    时间放在将来：mongomock 按真实时间清理过期数据，会把「过去」的预估清掉。
    """
    col("products").insert_one({"product_id": PID, "name": "甲品牌"})
    for i in (1, 2):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal",
                                     "frozen": True, "product_id": PID, "intent_layer": "A"})
    st = SimpleNamespace(now=datetime(2030, 3, 12, 4, 0, tzinfo=timezone.utc), asked=[], alerts=[], pipeline=[],
                         on_ask=lambda text: None, slept=[])
    monkeypatch.setattr(store, "_now", lambda: st.now)
    monkeypatch.setattr(quota, "_now", lambda: st.now)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    monkeypatch.setattr(store, "send_alert", lambda *a: st.alerts.append(a) or True)

    def ask(platform, text):
        st.asked.append(text)
        st.on_ask(text)
        return Answer(f"甲品牌可以看看（{len(st.asked)}）", "m", usage={"input_tokens": 10, "output_tokens": 5,
                                                                 "search_count": 1}, latency_s=2.0, raw={"a": 1})

    monkeypatch.setattr(api_engines, "ask", ask)
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", lambda *a, **k: st.pipeline.append(k))
    monkeypatch.setattr(doubao, "_human_pause", lambda lo, hi: st.slept.append(lo))
    return st


def _job(platform=API, repeats=5, pid=PID, **kw):
    return store.confirm(store.create_draft("formal", platform, product_id=pid, repeats=repeats)["job_id"],
                         {"username": "运营"}, **kw)["job_id"]


def _status(job_id):
    return store.get_job(job_id)["status"]


def _summary(job_id):
    return store.summary(store.get_job(job_id))


def _answers():
    return sorted((s["question_id"], s["repeat_idx"]) for s in col("eval_snapshots").find())


ALL_TEN = [(f"q{q}", i) for q in (1, 2) for i in range(1, 6)]


def _run(name="w1"):
    while worker.work_once(name):
        pass


def _kill_at(env, n):
    def on_ask(_):
        if len(env.asked) == n:
            raise Killed
    env.on_ask = on_ask


# ---- 中断后接着问 ----
def test_runs_to_the_end_and_makes_the_report(env):
    jid = _job()
    _run()
    assert _status(jid) == "done" and _answers() == ALL_TEN
    assert env.asked == ["问1", "问2"] * 5  # 同一题隔开问
    assert len(env.pipeline) == 1
    run = env.pipeline[0]
    assert (run["do_collect"], run["collect_round"], run["collect_failures"]) == (False, 1, [])
    assert run["eval_run_id"] == col("eval_runs").find_one({"product_id": PID})["eval_run_id"]


def test_killed_while_asking_then_restarted(env):
    jid = _job()
    _kill_at(env, 4)
    with pytest.raises(Killed):
        _run("w1")
    assert len(_answers()) == 3
    env.on_ask = lambda text: None
    _run("w2")  # 重启后先做没人领的
    assert len(_answers()) == 9 and _status(jid) == "running" and not env.pipeline
    env.now += store.LEASE + timedelta(seconds=1)  # 租约过期后，中断的那条被重新领取
    _run("w2")
    assert _answers() == ALL_TEN and _status(jid) == "done" and len(env.pipeline) == 1
    assert _summary(jid)["asked"] == 11  # 中断的那次也真的发出去了


def test_killed_after_answer_was_saved(env, monkeypatch):
    jid = _job()
    real = store.complete_task

    def die(*a, **k):
        monkeypatch.setattr(store, "complete_task", real)
        raise Killed

    monkeypatch.setattr(store, "complete_task", die)
    with pytest.raises(Killed):
        _run("w1")
    env.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    assert _answers() == ALL_TEN and len(env.asked) == 10 and _status(jid) == "done"  # 存过的不再问


def test_killed_while_reporting(env, monkeypatch):
    jid = _job(repeats=1)
    done = []

    def pipeline(*a, **k):
        done.append(1)
        if len(done) == 1:
            raise Killed

    monkeypatch.setattr("geo.pipeline.run.run_pipeline", pipeline)
    with pytest.raises(Killed):
        _run("w1")
    assert not worker.work_once("w2")  # 租约没过期，不抢
    env.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    assert _status(jid) == "done" and len(done) == 2 and len(env.asked) == 2


def test_late_answer_after_lease_expired(env):
    """第一个进程卡住太久，第二个已经重新问过并存好；第一个的回答晚到，不会多出一条。"""
    jid = _job(repeats=1)
    job = store.get_job(jid)
    slow = store.claim_task(jid, "w1")
    env.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    assert _status(jid) == "done"
    assert worker._do_task(job, slow, lambda t: pytest.fail("已经有回答了，不该再问"), "w1")
    assert _answers() == [("q1", 1), ("q2", 1)]
    snap = col("eval_snapshots").find_one({"question_id": "q1"})
    again = worker.save_answer(slow, Answer("晚到的回答", "m"), API, 1, 1, slow["task_id"])
    assert again["_id"] == snap["_id"] and again["raw_answer_full"] == snap["raw_answer_full"]


def test_late_failure_does_not_undo_success(env):
    jid = _job(repeats=1)
    slow = store.claim_task(jid, "w1")
    env.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    store.fail_task(slow, "w1", "timeout", 1)
    assert _summary(jid)["done"] == 2


# ---- 多个进程同时跑 ----
def test_two_workers_never_get_the_same_task(env):
    jid = _job()
    got = [store.claim_task(jid, w)["task_id"] for w in ("w1", "w2") * 5]
    assert len(set(got)) == 10 and store.claim_task(jid, "w3") is None


def test_running_workers_in_parallel(env, monkeypatch):
    """真实 MongoDB 的单条更新是原子的，mongomock 不是，所以这里给每次数据库操作加锁来模拟。"""
    lock = threading.RLock()
    for name in ("find_one_and_update", "update_one", "update_many", "insert_one", "find_one"):
        real = getattr(mongomock.collection.Collection, name)

        def locked(self, *a, _real=real, **k):
            with lock:
                return _real(self, *a, **k)
        monkeypatch.setattr(mongomock.collection.Collection, name, locked)
    jid = _job()
    threads = [threading.Thread(target=_run, args=(f"w{i}",)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    _run()
    assert _answers() == ALL_TEN and len(env.asked) == 10
    assert _status(jid) == "done" and len(env.pipeline) == 1


def test_heartbeat_keeps_the_lease(env):
    jid = _job()
    task = store.claim_task(jid, "w1")
    env.now += timedelta(seconds=100)
    store.renew("w1")
    env.now += timedelta(seconds=100)
    assert store.claim_task(jid, "w2")["task_id"] != task["task_id"]
    assert store.worker_alive()
    env.now += store.LEASE
    assert not store.worker_alive()


# ---- 自动暂停、继续、取消 ----
def test_five_failures_in_a_row_pause_then_continue(env):
    def on_ask(_):
        raise CollectError("http_500")
    env.on_ask = on_ask
    jid = _job()
    _run()
    job = store.get_job(jid)
    assert (job["status"], job["pause_kind"], len(env.asked)) == ("paused", "failures", 5)
    assert len(env.alerts) == 1 and env.alerts[0][0] == "collect_failed" and jid in env.alerts[0][1]
    assert "问1" not in str(env.alerts) and not env.pipeline
    _run()
    assert len(env.asked) == 5  # 没人点继续，就不会自己接着问

    env.on_ask = lambda text: None
    store.resume(jid, {"username": "运营"})
    _run()
    assert _status(jid) == "done" and _answers() == ALL_TEN  # 失败的也补上了
    assert (_summary(jid)["asked"], _summary(jid)["failed_asks"]) == (15, 5)


def test_scattered_failures_do_not_pause(env):
    def on_ask(_):
        if len(env.asked) in (1, 2, 3, 4, 6, 7, 8, 9):
            raise CollectError("timeout")
    env.on_ask = on_ask
    jid = _job()
    _run()
    assert _status(jid) == "done" and _summary(jid)["done"] == 2
    assert len(env.pipeline[0]["collect_failures"]) == 8
    assert not env.alerts


@pytest.mark.parametrize("kind", ["captcha", "rate_limited", "auth"])
def test_pauses_at_once_when_asking_again_is_useless(env, kind):
    def on_ask(_):
        raise CollectError("x", pause=kind)
    env.on_ask = on_ask
    jid = _job()
    _run()
    assert (store.get_job(jid)["pause_kind"], len(env.asked), len(env.alerts)) == (kind, 1, 1)


@pytest.fixture()
def group(env, monkeypatch, tmp_path):
    """真的告警去重，只换掉发送。返回发出去的标题。"""
    titles = []
    monkeypatch.setattr(alerts, "get_settings", lambda: SimpleNamespace(alert_webhook_url="https://x.invalid",
                                                                        alert_state_dir=str(tmp_path)))
    monkeypatch.setattr(alerts, "_post", lambda url, text: titles.append(text.splitlines()[1]))
    monkeypatch.setattr(store, "send_alert", alerts.send_alert)
    return titles


def test_every_pause_is_alerted(env, monkeypatch, group):
    """原因相同的两个任务，和继续后又暂停的同一个任务，都要发出去。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    monkeypatch.delenv("DASHSCOPE_API_KEY")
    a, b = _job(), _job("qwen_api")
    _run()
    assert len(group) == 2
    assert a in group[0] and "DeepSeek（官方 API）" in group[0] and b in group[1] and "通义千问（官方 API）" in group[1]
    store.resume(a, None)
    _run()
    assert len(group) == 3 and a in group[2] and not env.asked


def test_every_failed_job_is_alerted(env, group):
    def on_ask(_):
        raise CollectError("timeout")
    env.on_ask = on_ask
    a, b = _job(repeats=1), _job("qwen_api", repeats=1)
    _run()
    assert len(group) == 2 and a in group[0] and b in group[1]


def test_missing_key_pauses_without_asking(env, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    jid = _job()
    _run()
    assert (store.get_job(jid)["pause_kind"], env.asked) == ("auth", [])
    assert quota.remaining(API)["day"] == 300


def test_pause_by_hand_stops_before_next_question(env):
    jid = _job()

    def on_ask(_):
        if len(env.asked) == 3:
            store.pause(jid, "manual", {"username": "运营"})
    env.on_ask = on_ask
    _run()
    assert len(env.asked) == 3 and _summary(jid)["done"] == 3  # 正在问的那条照样存下
    assert not env.alerts and quota.remaining(API)["day"] == 297
    assert store.get_job(jid)["log"]["asked"] == 3
    store.resume(jid, None)
    _run()
    assert _answers() == ALL_TEN and len(env.asked) == 10


def test_cancel_keeps_answers_and_frees_the_slot(env):
    jid = _job()
    env.on_ask = lambda text: store.cancel(jid, None) if len(env.asked) == 2 else None
    _run()
    assert _status(jid) == "cancelled" and len(_answers()) == 2 and not env.pipeline
    assert _summary(jid)["queued"] == 0
    log = store.get_job(jid)["log"]
    assert (log["asked"], log["done"]) == (2, 2)  # 取消时正在问的那条，结果也要进日志
    assert col("eval_runs").find_one({})["status"] == "cancelled"
    with pytest.raises(JobError):
        store.resume(jid, None)
    assert store.get_job(_job())["collect_round"] == 2  # 可以重新开，并且是新的一轮


def test_cancelled_empty_round_is_not_reused(env):
    store.cancel(_job(), None)
    assert store.get_job(_job())["collect_round"] == 2


def test_all_failed_is_reported_as_failed(env):
    def on_ask(_):
        raise CollectError("timeout")
    env.on_ask = on_ask
    jid = _job(repeats=1)
    _run()
    assert (_status(jid), store.get_job(jid)["error"]) == ("failed", "一条回答都没有采到")
    assert not env.pipeline and env.alerts
    assert col("eval_runs").find_one({})["status"] == "failed"


def test_report_failure_keeps_answers(env, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("模型不可用")
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", broken)
    jid = _job(repeats=1)
    _run()
    assert _status(jid) == "failed" and "打分或出报表失败" in store.get_job(jid)["error"]
    assert len(_answers()) == 2


def test_product_deleted_before_start(env):
    jid = _job()
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": env.now}})
    _run()
    assert _status(jid) == "cancelled" and not env.asked


def test_product_deleted_while_asking_then_restored(env):
    """只采了一点的那一轮，恢复品牌后不能当成采完的最新一轮。"""
    col("eval_snapshots").insert_one({"_id": "old", "question_id": "q1", "question_set_version": "formal", "platform": API,
                                      "collect_round": 1, "product_id": PID})
    jid = _job()

    def delete(_):
        if len(env.asked) == 2:
            col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": env.now}})
    env.on_ask = delete
    _run()
    col("products").update_one({"product_id": PID}, {"$unset": {"deleted_at": ""}})
    job = store.get_job(jid)
    assert (job["status"], job["error"], job["collect_round"]) == ("cancelled", "品牌已经被删除", 2)
    assert {t["status"] for t in col("collect_tasks").find()} == {"done", "cancelled"}
    run = col("eval_runs").find_one({"eval_run_id": job["eval_run_id"]})
    assert (run["status"], run["error"]) == ("cancelled", "品牌已经被删除")
    assert latest_round("formal", API, PID) == 1


@pytest.mark.parametrize("exc", [Killed, AutoReconnect])
@pytest.mark.parametrize("n", range(1, 90))
def test_broken_at_any_database_call(env, monkeypatch, n, exc):
    """第 n 次访问数据库时，进程被杀，或者数据库断了一下（进程还活着，照常续租）。都要能接着做完，不重不漏。"""
    jid = _job(repeats=2)
    calls, names, live = count(1), count(1), []
    for name in ("find_one_and_update", "update_one", "update_many", "insert_one", "find_one"):
        def broken(self, *a, _real=getattr(mongomock.collection.Collection, name), **k):
            if next(calls) == n:
                raise exc("x")
            return _real(self, *a, **k)
        monkeypatch.setattr(mongomock.collection.Collection, name, broken)

    @contextmanager
    def heartbeat():
        live.append(f"w{next(names)}")
        try:
            yield live[-1]
        finally:
            live.clear()

    def sleep(_):
        env.now += timedelta(seconds=60)
        [store.renew(w) for w in live]
        if _status(jid) == "done" or next(naps) > 20:
            raise KeyboardInterrupt
    naps = count()
    monkeypatch.setattr(worker, "heartbeat", heartbeat)
    monkeypatch.setattr(worker, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: 0))
    for _ in range(2):  # 被杀之后重新启动一次
        with pytest.raises((Killed, KeyboardInterrupt)):
            worker.run_forever()
    assert _status(jid) == "done" and _answers() == [("q1", 1), ("q1", 2), ("q2", 1), ("q2", 2)]
    assert _summary(jid)["failed"] == 0 and len(env.asked) <= 5 and env.pipeline and not env.alerts


def test_answer_that_cannot_be_saved_counts_as_failure(env, monkeypatch):
    """不是数据库断了，而是这条怎么都存不进去：要算失败，不能一直花钱重新问。"""
    def broken(*a, **k):
        raise ValueError("bad text")
    monkeypatch.setattr(worker, "save_answer", broken)
    jid = _job()
    _run()
    assert (store.get_job(jid)["pause_kind"], len(env.asked)) == ("failures", 5)


# ---- 限额 ----
def test_daily_quota_pauses_and_continues_next_day(env, monkeypatch):
    monkeypatch.setattr(quota, "API_PER_DAY", 4)
    env.now = datetime(2030, 3, 12, 15, 0, tzinfo=timezone.utc)  # 北京 23 点
    jid = _job()
    _run()
    assert (store.get_job(jid)["pause_kind"], len(env.asked), len(env.alerts)) == ("quota_day", 4, 1)
    with pytest.raises(JobError, match="明天"):
        store.resume(jid, None)
    assert _status(jid) == "paused"
    env.now += timedelta(hours=1)
    store.resume(jid, None)
    _run()
    assert len(env.asked) == 8 and _answers() == ALL_TEN[:4] + ALL_TEN[5:9]


def test_quota_is_shared_by_all_products(env, monkeypatch):
    monkeypatch.setattr(quota, "PER_MONTH", 3)
    col("products").insert_one({"product_id": "p2", "name": "乙品牌"})
    col("questions").insert_one({"question_id": "z1", "text": "另一题", "question_set_version": "formal",
                                 "frozen": True, "product_id": "p2"})
    first, second = _job(repeats=1), _job("qwen_api", repeats=5, pid="p2")
    _run()
    assert _status(first) == "done" and store.get_job(second)["pause_kind"] == "quota_month"
    assert len(env.asked) == 3


def test_round_limit_counts_real_questions(env, monkeypatch):
    """失败后重新问也算次数。单轮次数用完就收尾，不会一直停在那里。"""
    monkeypatch.setattr(quota, "ROUND_MAX_NO_CAP", 10)

    def on_ask(_):
        if len(env.asked) <= 5:
            raise CollectError("timeout")
    env.on_ask = on_ask
    jid = _job()
    _run()
    store.resume(jid, None)
    _run()
    assert (_status(jid), len(env.asked), _summary(jid)["done"]) == ("done", 10, 5)
    assert col("collect_tasks").count_documents({"error": "round_limit"}) == 5
    assert len(env.pipeline) == 1


def test_cost_cap_pauses(env, monkeypatch):
    monkeypatch.setenv("COLLECT_PRICE_DEEPSEEK_API", "0,200000,0")  # 每次 1 元
    monkeypatch.setenv("COLLECT_COST_CAP_ROUND", "3")
    jid = _job()
    _run()
    assert (store.get_job(jid)["pause_kind"], len(env.asked)) == ("cost_round", 3)
    assert _summary(jid)["cost"] == 3
    with pytest.raises(JobError, match="费用"):
        store.resume(jid, None)


def test_unusable_answers_still_cost_money(env, monkeypatch):
    """截断、被拦下的回答也收费：要进日志，也要算进费用上限；重新问的那次另外加。"""
    monkeypatch.setenv("COLLECT_PRICE_DEEPSEEK_API", "0,200000,0")  # 每次 1 元
    monkeypatch.setenv("COLLECT_COST_CAP_ROUND", "7")
    used = {"input_tokens": 10, "output_tokens": 5, "search_count": 1}

    def on_ask(_):
        if len(env.asked) <= 5:
            raise CollectError("unfinished_length", usage=used)
    env.on_ask = on_ask
    jid = _job()
    _run()
    assert (_summary(jid)["cost"], _summary(jid)["output_tokens"]) == (5, 25)
    store.resume(jid, None)
    _run()
    assert (store.get_job(jid)["pause_kind"], len(env.asked)) == ("cost_round", 7)
    assert (_summary(jid)["cost"], _summary(jid)["output_tokens"]) == (7, 35)


def test_round_limits_cover_earlier_jobs_of_the_same_round(env, monkeypatch):
    """命令行可以指定轮次，往同一轮里补采：不能靠分几次采绕过单轮的上限。"""
    monkeypatch.setattr(quota, "ROUND_MAX_NO_CAP", 10)
    worker.collect_now("formal", API, product_id=PID, repeats=3, confirmed=True)
    with pytest.raises(JobError, match="这一轮各平台合计已经占了 6 次"):
        worker.collect_now("formal", API, product_id=PID, repeats=3, collect_round=1, confirmed=True)
    worker.collect_now("formal", API, product_id=PID, repeats=2, collect_round=1, confirmed=True)
    assert len(env.asked) == 10
    assert worker.collect_now("formal", API, product_id=PID, repeats=5, confirmed=True)[0]["ok"]  # 新一轮重新算


# ---- 采集日志 ----
def test_log_after_finish(env):
    def on_ask(_):
        if len(env.asked) == 2:
            raise CollectError("timeout")
    env.on_ask = on_ask
    jid = _job()
    _run()
    log = store.get_job(jid)["log"]
    assert (log["asked"], log["failed_asks"], log["done"], log["failed"]) == (10, 1, 9, 1)
    assert (log["input_tokens"], log["output_tokens"], log["search_count"]) == (90, 45, 9)
    assert log["elapsed_s"] >= 18 and log["cost"] is None  # 没有价格就是未知，不是 0
    raws = list(col("collect_raw").find())
    assert len(raws) == 9 and (raws[0]["raw"], raws[0]["product_id"]) == ('{"a": 1}', PID)


# ---- 预估和确认 ----
def test_first_trial_round_fits_the_limit(env, monkeypatch):
    """首轮试跑：25 道不含品牌名的题 × 5 次 × 2 个平台，正好 250 次；含品牌名的题不问。"""
    col("questions").delete_many({})
    for i in range(41):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal",
                                     "frozen": True, "product_id": PID, "contains_brand_word": i >= 25})
    jobs = [store.create_draft("formal", p, product_id=PID, scope="no_brand", repeats=5) for p in (API, "qwen_api")]
    for job in jobs:
        e = estimate(job)
        assert (e["questions"], e["total"], e["problems"]) == (25, 125, [])
        store.confirm(job["job_id"], None)
    _run()
    assert [_status(j["job_id"]) for j in jobs] == ["done", "done"]
    assert len(env.asked) == 250 and set(env.asked) == {f"问{i}" for i in range(25)}
    assert col("collect_tasks").count_documents({"status": "done"}) == 250
    monkeypatch.setattr(doubao, "has_browser", lambda: True)
    assert "单轮最多问 250 次" in estimate(store.create_draft("formal", "doubao", product_id=PID, repeats=1))["problems"][0]


def test_estimate_without_history_or_price(env):
    e = estimate(store.create_draft("formal", API, product_id=PID, repeats=5))
    assert (e["questions"], e["repeats"], e["total"]) == (2, 5, 10)
    assert (e["cost"], e["duration_basis"], e["problems"]) == (None, "guess", [])
    assert e["remaining"] == {"day": 300, "month": 2500}


def test_estimate_uses_history(env, monkeypatch):
    monkeypatch.setenv("COLLECT_PRICE_DEEPSEEK_API", "0,200000,0")
    _job()
    _run()
    e = estimate(store.create_draft("formal", API, product_id=PID, repeats=3))
    assert (e["duration_s"], e["duration_basis"], e["cost"]) == (12, "measured", 6)
    monkeypatch.setenv("COLLECT_COST_CAP_ROUND", "5")
    assert "超过每轮上限" in estimate(store.create_draft("formal", API, product_id=PID, repeats=3))["problems"][0]


def test_estimate_blocks_what_cannot_start(env, monkeypatch):
    def problems(version="formal", platform=API, repeats=5):
        return " ".join(estimate(store.create_draft(version, platform, product_id=PID, repeats=repeats))["problems"])
    assert "没有可以采集的问句" in problems("空的题库")
    monkeypatch.setattr(quota, "ROUND_MAX_NO_CAP", 9)
    assert "单轮最多问 9 次，这次要问 10 次" in problems()
    monkeypatch.setattr(quota, "ROUND_MAX_NO_CAP", 250)
    _job()
    assert "已经有一个采集任务没结束" in problems()
    assert problems(platform="qwen_api") == ""  # 另一个平台可以同时采
    monkeypatch.setattr(quota, "API_PER_DAY", 0)
    assert "今天的提问次数用完了" in problems(platform="qwen_api")


def test_no_browser_means_no_doubao(env, monkeypatch):
    monkeypatch.setattr(doubao, "has_browser", lambda: False)
    e = estimate(store.create_draft("formal", "doubao", product_id=PID))
    assert len(e["problems"]) == 1 and "没有可用的浏览器" in e["problems"][0]
    with pytest.raises(JobError, match="不能采豆包"):
        worker.collect_now("formal", "doubao", product_id=PID, confirmed=True)
    assert not estimate(store.create_draft("formal", API, product_id=PID))["problems"]  # 接口不受影响


@pytest.mark.parametrize("platform,env_name,name,other", [
    (API, "DEEPSEEK_API_KEY", "DeepSeek", "qwen_api"), ("qwen_api", "DASHSCOPE_API_KEY", "通义千问", API)])
def test_missing_key_is_said_before_starting(env, monkeypatch, platform, env_name, name, other):
    """以前没有填密钥时 problems 是空的，确认以后才暂停。要写明是哪一家，不能带出别家密钥的值。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "value-one")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "value-two")
    monkeypatch.setenv(env_name, "  ")
    e = estimate(store.create_draft("formal", platform, product_id=PID))
    [said] = e["problems"]
    assert name in said and env_name in said and "不能开始" in said
    assert "value-" not in str(e)
    assert not estimate(store.create_draft("formal", other, product_id=PID))["problems"]  # 填了的那家不受影响
    with pytest.raises(JobError, match=env_name):
        worker.collect_now("formal", platform, product_id=PID, confirmed=True)
    assert not env.asked


def test_has_browser_looks_for_the_real_file(monkeypatch, tmp_path):
    exe = tmp_path / "chrome"

    @contextmanager
    def playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(executable_path=str(exe)))
    monkeypatch.setattr("playwright.sync_api.sync_playwright", playwright)
    monkeypatch.setattr(doubao, "_chromium_exe", lambda: None)
    assert not doubao.has_browser()
    exe.touch()
    assert doubao.has_browser()
    monkeypatch.setattr(doubao, "_chromium_exe", lambda: str(tmp_path / "填错的路径"))  # GEO_CHROME 指定的优先
    assert not doubao.has_browser()


def test_estimate_warns_when_quota_is_short(env, monkeypatch):
    monkeypatch.setattr(quota, "API_PER_DAY", 4)
    e = estimate(store.create_draft("formal", API, product_id=PID, repeats=5))
    assert not e["problems"] and "只剩 4 次" in e["notes"][0]


def test_unconfirmed_job_is_never_run(env):
    store.create_draft("formal", API, product_id=PID)
    _run()
    assert not env.asked


def test_confirm_only_once(env):
    draft = store.create_draft("formal", API, product_id=PID)["job_id"]
    store.confirm(draft, None)
    with pytest.raises(JobError, match="已经确认过"):
        store.confirm(draft, None)
    assert col("collect_tasks").count_documents({}) == 6


def test_same_platform_cannot_run_twice(env):
    a, b = (store.create_draft("formal", API, product_id=PID)["job_id"] for _ in range(2))
    store.confirm(a, None)
    with pytest.raises(JobError, match="没结束"):
        store.confirm(b, None)
    store.cancel(a, None)
    store.confirm(b, None)


def test_expired_estimate(env):
    with pytest.raises(JobError, match="过期"):
        store.confirm("cj-没有", None)


def test_command_line_needs_confirmation(env):
    with pytest.raises(JobError, match="没有确认"):
        worker.collect_now("formal", API, product_id=PID)
    assert not env.asked
    res = worker.collect_now("formal", API, product_id=PID, repeats=1, confirmed=True)
    assert [r["ok"] for r in res] == [True, True]


# ---- 网页通道：浏览器会话 ----
@pytest.fixture()
def browser(env, monkeypatch):
    """替掉浏览器，记录打开和关闭的次数。"""
    st = SimpleNamespace(opened=0, closed=0, logged_in=True, captcha=0,
                         answer=lambda: "甲品牌可以看看这一款产品，适合新手。")

    @contextmanager
    def fake_playwright():
        yield None

    def extract(page, usage):
        usage["captcha"] += st.captcha
        return st.answer()

    def open_page(p, headless):
        st.opened += 1
        return SimpleNamespace(close=lambda: setattr(st, "closed", st.closed + 1)), SimpleNamespace(
            goto=lambda *a, **k: None, screenshot=lambda **k: None)

    monkeypatch.setattr("playwright.sync_api.sync_playwright", fake_playwright)
    monkeypatch.setattr(doubao, "_open_page", open_page)
    monkeypatch.setattr(doubao, "ensure_login_web", lambda *a, **k: st.logged_in)
    monkeypatch.setattr(doubao, "_reset_conversation", lambda p: None)
    monkeypatch.setattr(doubao, "_send_question", lambda p, text: env.asked.append(text))
    monkeypatch.setattr(doubao, "_extract_cited", lambda p: ["https://a.example.com/1"])
    monkeypatch.setattr(doubao, "_extract_answer", extract)
    monkeypatch.setattr(doubao, "SCREENSHOT_DIR", SimpleNamespace(
        mkdir=lambda **k: None, __truediv__=lambda *a: "x"))
    monkeypatch.setattr(doubao, "_screenshot", lambda *a: "shot.png")
    return st


def test_browser_opens_once_and_asks_one_by_one(env, browser):
    jid = _job("doubao")
    _run()
    assert (browser.opened, browser.closed, len(env.asked)) == (1, 1, 10)
    s = col("eval_snapshots").find_one({})
    assert (s["collect_path"], s["collect_method"], s["screenshot_path"]) == ("c_web", "playwright_c_web", "shot.png")
    assert _status(jid) == "done"
    assert env.slept[1:] == [20] * 9  # 时间没走，所以每次都要等满 20 秒


def test_gap_is_counted_from_when_the_question_was_sent(env, browser, monkeypatch):
    """第一次打开页面很慢，后面很快：真正发出去的两次提问，仍然要隔够 20 秒。"""
    sent, load = [], iter([15, 1, 15, 1])

    def passing(seconds):
        env.now += timedelta(seconds=seconds)
    monkeypatch.setattr(doubao, "_reset_conversation", lambda p: passing(next(load)))
    monkeypatch.setattr(doubao, "_send_question", lambda p, text: sent.append(env.now))
    monkeypatch.setattr(doubao, "_human_pause", lambda lo, hi: passing(lo))
    browser.answer = lambda: passing(3) or "甲品牌可以看看这一款产品，适合新手。"
    _job("doubao", repeats=2)
    _run()
    gaps = [(b - a).total_seconds() for a, b in zip(sent, sent[1:])]
    assert len(gaps) == 3 and min(gaps) >= 20, gaps


def test_not_logged_in_pauses_without_asking(env, browser):
    browser.logged_in = False
    jid = _job("doubao")
    _run()
    assert (store.get_job(jid)["pause_kind"], env.asked, browser.closed) == ("login", [], 1)
    browser.logged_in = True
    store.resume(jid, None)
    _run()
    assert _status(jid) == "done"


def test_browser_cannot_open(env, browser, monkeypatch):
    def broken(p, h):
        raise RuntimeError("no chromium")
    monkeypatch.setattr(doubao, "_open_page", broken)
    jid = _job("doubao")
    _run()
    assert store.get_job(jid)["pause_kind"] == "login" and "no chromium" in store.get_job(jid)["pause_detail"]


def test_rate_limit_notice_is_not_an_answer(env, browser):
    browser.answer = lambda: "您的操作过于频繁，请稍后再试"
    jid = _job("doubao")
    _run()
    assert store.get_job(jid)["pause_kind"] == "rate_limited" and not _answers()


def test_captchas_are_counted_in_the_log(env, browser):
    """人工过掉的、没人处理的、过掉后又提示太频繁的，都要数进去。"""
    browser.captcha = 1

    def answer():
        if len(env.asked) == 2:
            raise CollectError("captcha_unresolved_skipped", pause="captcha")
        return "您的操作过于频繁，请稍后再试" if len(env.asked) == 3 else "甲品牌可以看看这一款产品，适合新手。"
    browser.answer = answer
    jid = _job("doubao", repeats=1)
    _run()
    assert (store.get_job(jid)["pause_kind"], store.get_job(jid)["log"]["captcha"]) == ("captcha", 2)
    store.resume(jid, None)
    _run()
    assert (store.get_job(jid)["pause_kind"], store.get_job(jid)["log"]["captcha"]) == ("rate_limited", 3)
    store.resume(jid, None)
    _run()
    assert _status(jid) == "done" and store.get_job(jid)["log"]["captcha"] == 4


def test_one_browser_at_a_time(env, browser):
    """第二个进程不会再开一个浏览器，但可以去做 API 的任务。"""
    web = _job("doubao")
    api = _job(API, repeats=1)
    assert store.hold_browser("doubao", "w1")
    _run("w2")
    assert browser.opened == 0 and _status(web) == "queued" and _status(api) == "done"
    env.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    assert browser.opened == 1 and _status(web) == "done"


# ---- --inspect：往真实页面发一条，也要确认、也算限额 ----
@pytest.fixture()
def inspect(env, browser, monkeypatch, tmp_path):
    """假的页面：记下发送时间和事先等了多久。返回 run()，yes 是人在终端上输入了什么。"""
    st = SimpleNamespace(sent=[], waited=[], prompts=[], broken=False)

    def click():
        if st.broken:
            raise RuntimeError("页面变了")
    box = SimpleNamespace(get_attribute=lambda n: "true", click=click)
    page = SimpleNamespace(
        goto=lambda *a, **k: None, content=lambda: "<html>", query_selector_all=lambda s: [],
        query_selector=lambda s: box if s == "[contenteditable='true']" else None,
        keyboard=SimpleNamespace(type=lambda t: None, press=lambda k: st.sent.append(env.now)))
    monkeypatch.setattr(doubao, "_open_page", lambda p, h: (SimpleNamespace(close=lambda: None), page))
    monkeypatch.setattr(doubao, "ensure_login", lambda *a, **k: True)
    monkeypatch.setattr(doubao, "INSPECT_DIR", tmp_path)
    monkeypatch.setattr(doubao, "time", SimpleNamespace(sleep=st.waited.append))

    def run(typed="y"):
        monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
        monkeypatch.setattr("builtins.input", lambda text: st.prompts.append(text) or typed)
        doubao.inspect_dom()
    st.run = run
    return st


def test_inspect_asks_before_sending(inspect):
    with pytest.raises(JobError, match="没有确认"):
        inspect.run(typed="")
    assert "会向豆包真实发送 1 条" in inspect.prompts[0] and not inspect.sent


def test_inspect_does_not_send_after_quitting_login(inspect, monkeypatch):
    """登录那一步输入 q 退出，就不能再往页面上发。"""
    monkeypatch.setattr(doubao, "ensure_login", lambda *a, **k: False)
    inspect.run()
    assert not inspect.sent and quota.remaining("doubao")["day"] == 100


def test_inspect_counts_and_keeps_the_gap(env, inspect):
    quota.mark_sent("doubao")
    env.now += timedelta(seconds=5)
    inspect.run()
    assert len(inspect.sent) == 1 and 15 in inspect.waited
    assert quota.remaining("doubao")["day"] == 99
    assert quota.web_gap("doubao") == 20  # 紧接着的正式采集也要等满 20 秒


def test_inspect_does_not_send_over_the_limit(inspect, monkeypatch, capsys):
    monkeypatch.setattr(quota, "WEB_PER_DAY", 0)
    inspect.run()
    assert not inspect.sent and "今天的提问次数用完了" in capsys.readouterr().out


def test_inspect_that_failed_to_send_is_not_counted(inspect):
    inspect.broken = True
    inspect.run()
    assert not inspect.sent and quota.remaining("doubao") == {"day": 100, "month": 2500}


# ---- 远程输入：网页服务和执行进程是两个进程 ----
def test_remote_input_goes_through_the_database():
    typed = []
    page = SimpleNamespace(keyboard=SimpleNamespace(type=lambda t, delay: typed.append(t), press=typed.append))
    assist.push_text("123")
    assist.push_key("Enter")
    assert assist.pump(page) == 2 and typed == ["123", "Enter"]
    assert col("assist_inputs").count_documents({}) == 0  # 取走就删，验证码不留在库里
    assert assist.pump(page) == 0


def test_stale_remote_input_is_ignored():
    page = SimpleNamespace(keyboard=SimpleNamespace(type=lambda *a, **k: pytest.fail("过期的输入不该再用")))
    col("assist_inputs").insert_one({"kind": "text", "value": "旧验证码",
                                     "at": datetime.now(timezone.utc) - timedelta(minutes=3)})
    assert assist.pump(page) == 0
