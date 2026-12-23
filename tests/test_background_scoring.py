"""打分：模型服务卡住或断开时很快停下、说清楚，恢复以后能接着做；重新打分和复测对比在后台做。品牌和回答都是虚构的。"""
from __future__ import annotations

import contextlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import services
from geo.collector import api_engines
from geo.collector.answers import Answer
from geo.db import col
from geo.diagnosis.fetch import MAX_SECONDS, Page
from geo.evalset.gate import check_release
from geo.evalset.runner import run_exam
from geo.facts.store import add_fact
from geo.jobs import quota, store, worker
from geo.jobs.estimate import estimate
from geo.jobs.store import JobError
from geo.llm import client as llm_client
from geo.pipeline.run import ModelDown, _score_step, run_pipeline
from geo.scheduler.retest import run_retest
from geo.scoring import r4
from geo.scoring.persist import unmeasured
from geo.utils.snapshots import finished_rounds, latest_round

PID, API = "p-back", "deepseek_api"
AT = datetime(2026, 12, 20, tzinfo=timezone.utc)


@pytest.fixture()
def model(monkeypatch):
    """换掉网络层。down 里的词出现在回答里，这次调用就超时（或抛别的错）；calls 数一共问了几次。"""
    for module in (llm_client, r4):
        monkeypatch.setattr(module, "llm_conf", lambda: ("http://127.0.0.1/v1", "m", ""))

    class Model:
        down: tuple[str, ...] = ()
        error: Exception = httpx.ReadTimeout("超时")
        calls = 0
        on_call = staticmethod(lambda: None)

    def handler(request: httpx.Request) -> httpx.Response:
        Model.calls += 1
        Model.on_call()
        system, user = (m["content"] for m in json.loads(request.content)["messages"])
        if any(word in user for word in Model.down):
            raise Model.error
        out = {"category": "recommend", "basis": "推荐星澜"} if "分档器" in system else {"brands": ["星澜"], "facts": []}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(out, ensure_ascii=False)}}]})

    real = httpx.Client
    monkeypatch.setattr(llm_client.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))
    return Model


def _add(answers, rnd=1):
    """一轮回答，每条一道题。题目按轮次共用，复测才有得比。"""
    if not col("products").find_one({"product_id": PID}):
        col("products").insert_one({"product_id": PID, "name": "星澜"})
    for i, text in enumerate(answers):
        col("questions").update_one({"question_id": f"q{i}"}, {"$set": {
            "text": f"问{i}", "question_set_version": "formal", "frozen": True, "product_id": PID}}, upsert=True)
        col("eval_snapshots").insert_one({
            "_id": f"s{rnd}-{i}", "question_id": f"q{i}", "question_set_version": "formal", "product_id": PID,
            "platform": API, "collect_path": "official_api", "scoring_eligible": True, "is_sample": False,
            "model_or_product_version": "m", "collect_method": "t", "raw_answer_full": text,
            "collect_round": rnd, "repeat_idx": 1, "collected_at": AT, "cited_urls": []})


def _scored():
    """{回答编号: 测到了没有}"""
    return {s["snapshot_id"]: not unmeasured(s) for s in col("scores").find({"product_id": PID})}


# ---- 等多久 ----
@pytest.mark.parametrize("read, connect", [(300, 10), (8, 8)])
def test_connecting_has_its_own_short_limit(monkeypatch, read, connect):
    """读可以等 300 秒，建立连接不行：主机不通时，每次都等满 300 秒太久。"""
    monkeypatch.setattr(llm_client, "llm_conf", lambda: ("http://127.0.0.1/v1", "m", ""))
    with llm_client._client(read) as c:
        assert (c.timeout.connect, c.timeout.read) == (connect, read)


# ---- 打分：连续几条都没有回应就停 ----
@pytest.mark.parametrize("error", [httpx.ReadTimeout("超时"), httpx.ConnectError("拒绝连接")])
def test_scoring_stops_when_the_model_does_not_answer(model, error):
    _add(["推荐星澜。"] * 2 + ["推荐星澜，卡住。"] * 20)
    model.down, model.error = ("卡住",), error
    with pytest.raises(ModelDown, match="模型服务没有回应"):
        _score_step("formal", API, PID)
    assert model.calls == 4 + 6  # 三条没有回应就停，后面 17 条不再等
    scored = _scored()
    assert scored["s1-0"] and scored["s1-1"] and len(scored) == 5  # 打好的留着
    assert not any(scored[f"s1-{i}"] for i in (2, 3, 4))


def test_scoring_goes_on_after_the_model_is_back(model):
    """卡住时点了几次重新打分，也不能把这几条的机会用完：恢复以后都要补上。"""
    _add(["推荐星澜，卡住。"] * 5)
    model.down = ("卡住",)
    for _ in range(4):
        with pytest.raises(ModelDown):
            _score_step("formal", API, PID)
    model.down = ()
    assert _score_step("formal", API, PID)["scored"] == 5
    assert list(_scored().values()) == [True] * 5


def test_answers_that_never_ask_the_model_do_not_hide_an_outage(model):
    """没提到品牌的回答不用问模型，夹在中间不能算「模型好了」。"""
    _add(["推荐星澜，卡住。", "云岫不错。"] * 10)
    model.down = ("卡住",)
    with pytest.raises(ModelDown):
        _score_step("formal", API, PID)
    assert model.calls == 6


def test_scattered_timeouts_do_not_stop_scoring(model):
    _add(["推荐星澜，卡住。", "推荐星澜，卡住。", "推荐星澜。"] * 4)
    model.down = ("卡住",)
    assert _score_step("formal", API, PID)["scored"] == 12
    assert sum(_scored().values()) == 4


def test_answers_too_long_for_the_model_do_not_block_forever(model, monkeypatch):
    """服务是好的，只是这几条太长、每次抽取都超时：用完机会以后要能过去，不能一直卡在这里出不了报表。"""
    _add(["推荐星澜，卡住。"] * 3 + ["推荐星澜。"])
    model.down = ("卡住",)
    real = r4.extract.ask_json
    monkeypatch.setattr(r4.extract, "ask_json", lambda system, user, **kw: real(
        system, user.replace("卡住", "") if "分档器" in system else user, **kw))
    for _ in range(3):
        with pytest.raises(ModelDown):
            _score_step("formal", API, PID)
    assert _score_step("formal", API, PID)["scored"] == 1


def test_command_line_run_scores_its_own_unfinished_round(model, clock, monkeypatch):
    """命令行一条龙采到一半停下（额度用完、被限流），后面照样出这一轮的报表：打分不能把它跳过去。"""
    _add(["推荐星澜。"] * 3)
    col("collect_jobs").insert_one({"job_id": "cj-cli", "status": "paused", "product_id": PID, "platform": API,
                                    "question_set_version": "formal", "collect_round": 1, "confirmed_at": clock.now})
    assert run_pipeline("formal", API, do_collect=False, product_id=PID, collect_round=1)["score"]["scored"] == 3


def test_retest_stops_too(model):
    _add(["推荐星澜，卡住。"] * 10, rnd=1)
    _add(["推荐星澜，卡住。"] * 10, rnd=2)
    model.down = ("卡住",)
    with pytest.raises(ModelDown):
        run_retest("formal", API, product_id=PID)
    assert model.calls == 6 and not col("retest_comparisons").count_documents({})


# ---- 采集任务收尾时碰到 ----
@pytest.fixture()
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(store, "send_alert", lambda *a: sent.append(a) or True)
    return sent


def _run(name="w1"):
    while worker.work_once(name):
        pass


@pytest.fixture()
def collected(monkeypatch, tmp_path):
    """采一轮，answers 是每道题的回答。返回任务编号，还没有收尾。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr("geo.report.generator.REPORT_DIR", tmp_path)

    def go(answers):
        col("products").insert_one({"product_id": PID, "name": "星澜"})
        for i, _ in enumerate(answers):
            col("questions").insert_one({"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal",
                                         "frozen": True, "product_id": PID})
        left = list(answers)
        monkeypatch.setattr(api_engines, "ask", lambda p, t: Answer(left.pop(0), "m"))
        return store.confirm(store.create_draft("formal", API, product_id=PID, repeats=1)["job_id"], None)["job_id"]
    return go


def test_job_fails_and_alerts_when_the_model_does_not_answer(model, alerts, collected):
    """原来：每条都等满，一轮要卡一天多，最后任务还是「完成」，没有告警。"""
    model.down = ("卡住",)
    jid = collected(["推荐星澜，卡住。"] * 8)
    _run()
    job = store.get_job(jid)
    assert job["status"] == "failed" and "模型服务没有回应" in job["error"] and "重新打分并出报表" in job["error"]
    assert model.calls == 6 and not col("report_runs").count_documents({})
    assert len(alerts) == 1 and "模型服务没有回应" in alerts[0][1] and "推荐星澜" not in str(alerts)
    assert col("eval_snapshots").count_documents({}) == 8 and store.open_job(PID, API) is None


# ---- 重新打分、复测对比：交给执行进程做 ----
OPERATOR = {"username": "运营", "role": "operator", "user_id": "u1"}


class Killed(BaseException):
    """模拟进程被杀：谁都拦不住。"""


@pytest.fixture()
def clock(monkeypatch, tmp_path):
    """可以拨动的时间，报表写到临时目录。时间放在将来：mongomock 按真实时间清理过期数据。"""
    class Clock:
        now = datetime(2030, 3, 12, 4, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(store, "_now", lambda: Clock.now)
    monkeypatch.setattr(quota, "_now", lambda: Clock.now)
    monkeypatch.setattr("geo.report.generator.REPORT_DIR", tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    return Clock


def _rescore(platform=API):
    return services.make_report("formal", platform, user=OPERATOR, product_id=PID)["job_id"]


def _retest(platform=API):
    return services.start_retest("formal", platform, "previous", user=OPERATOR, product_id=PID)["job_id"]


def _status(job_id):
    return store.get_job(job_id)["status"]


def _collect(monkeypatch=None, answer="推荐星澜。"):
    """确认一个采集任务，还没有开始问。"""
    if monkeypatch:
        monkeypatch.setattr(api_engines, "ask", lambda p, t: Answer(answer, "m"))
    return store.confirm(store.create_draft("formal", API, product_id=PID, repeats=1)["job_id"], None)["job_id"]


def test_rescoring_is_done_by_the_worker(model, alerts, clock):
    _add(["推荐星澜。"] * 3)
    jid = _rescore()
    assert model.calls == 0 and _status(jid) == "queued"  # 只排队，不在请求里打
    _run()
    job = store.get_job(jid)
    assert (job["status"], job["score_done"], job["score_total"], job["collect_round"]) == ("done", 3, 3, 1)
    assert all(_scored().values()) and col("report_runs").count_documents({"collect_round": 1}) == 1
    [run] = col("eval_runs").find()
    assert (run["status"], run["chain"], run["eval_run_id"]) == ("finished", ["score", "diagnose", "report"], job["eval_run_id"])
    assert quota.remaining(API)["day"] == 300 and not col("collect_tasks").count_documents({}) and not alerts


def test_retest_is_done_by_the_worker(model, clock):
    _add(["推荐星澜。"] * 2, rnd=1)
    _add(["推荐星澜。"] * 2, rnd=2)
    jid = _retest()
    assert model.calls == 0 and not col("retest_comparisons").count_documents({})
    _run()
    [c] = col("retest_comparisons").find()
    assert (_status(jid), c["base_round"], c["cur_round"]) == ("done", 1, 2)
    assert store.get_job(jid)["score_total"] == 4 and all(_scored().values())  # 两轮都补打


def test_only_one_scoring_job_per_brand_and_platform(model, clock):
    _add(["推荐星澜。"] * 2)
    jid = _rescore()
    for again in (_rescore, _retest):  # 复测也要补打分，和重新打分抢的是同一批回答
        with pytest.raises(JobError, match="重新打分.*还没做完"):
            again()
    col("eval_snapshots").update_one({"_id": "s1-1"}, {"$set": {"platform": "qwen_api"}})
    assert _rescore("qwen_api") != jid  # 别的平台不受影响
    _run()
    assert model.calls == 4 and col("report_runs").count_documents({}) == 2
    _rescore()  # 做完了可以再来


def test_rescoring_and_collecting_do_not_block_each_other(model, clock, monkeypatch):
    """采集停在那里等额度可能要等一天，这时旧的一轮照样能重新打分；反过来也不挡新的采集。"""
    _add(["推荐星澜。"] * 2)
    paused = _collect(monkeypatch)
    store.pause(paused, "manual", OPERATOR)
    jid = _rescore()
    assert store.get_job(jid)["collect_round"] == 1
    _run()
    assert (_status(jid), _status(paused)) == ("done", "paused")
    store.cancel(paused, OPERATOR)
    _rescore()
    draft = store.create_draft("formal", API, product_id=PID, repeats=1)
    assert estimate(draft)["problems"] == []
    store.confirm(draft["job_id"], None)


def test_answers_still_being_collected_are_left_alone(model, clock):
    """采到一半的那一轮，等它采完自己打分，不顺带打。"""
    _add(["推荐星澜。"] * 2, rnd=1)
    _add(["推荐星澜。"], rnd=2)
    col("collect_jobs").insert_one({"job_id": "cj-half", "status": "paused", "product_id": PID, "platform": API,
                                    "question_set_version": "formal", "collect_round": 2, "confirmed_at": clock.now})
    _rescore()
    _run()
    assert set(_scored()) == {"s1-0", "s1-1"}


def test_collected_round_waits_for_the_scoring_job(model, clock, monkeypatch):
    """采完要收尾时，重新打分还没做完：等它做完再收尾，不同时打。"""
    _add(["推荐星澜。"] * 2)
    rescore = store.get_job(_rescore())
    assert store.claim_finish(rescore["job_id"], "w1")  # 一个进程正在重新打分
    jid = _collect(monkeypatch)
    _run("w2")
    assert store.summary(store.get_job(jid))["done"] == 2 and _status(jid) == "running"
    assert model.calls == 0
    clock.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    assert (_status(rescore["job_id"]), _status(jid)) == ("done", "done")
    assert model.calls == 8 and col("report_runs").count_documents({}) == 2


def test_collected_round_waiting_to_be_scored_cannot_be_stopped(client, model, clock, monkeypatch):
    """问完了，在等别的打分做完：这时取消，采齐的一轮会当成没采完，再也出不了报表。"""
    _add(["推荐星澜。"] * 2)
    rescore = store.get_job(_rescore())
    assert store.claim_finish(rescore["job_id"], "w1")
    jid = _collect(monkeypatch)
    _run("w2")
    for action in ("cancel", "pause"):
        r = client.post(f"/api/runs/jobs/{jid}/{action}")
        assert r.status_code == 409 and "采集已经结束" in r.json()["detail"]
    store.cancel(rescore["job_id"], OPERATOR)
    _run("w2")
    assert _status(jid) == "done" and finished_rounds("formal", API, PID) == [1, 2]


def test_command_line_collecting_does_not_wait_for_scoring(model, clock, monkeypatch):
    """命令行采集不打分。执行进程没启动时，排着的重新打分不会动，不能让它一直等。"""
    _add(["推荐星澜。"] * 2)
    _rescore()
    monkeypatch.setattr(api_engines, "ask", lambda p, t: Answer("推荐星澜。", "m"))
    job = store.create_draft("formal", API, product_id=PID, repeats=1)
    jid = store.confirm(job["job_id"], None, pipeline=False)["job_id"]
    while worker.run_job(store.get_job(jid), "cli"):
        pass
    assert _status(jid) == "done" and model.calls == 0


def test_no_rescoring_while_a_collected_round_is_being_scored(model, clock, monkeypatch):
    _add(["推荐星澜。"] * 2)
    jid = _collect(monkeypatch)
    refused = []

    def click():
        if store.get_job(jid).get("stage") == "report" and not refused:
            for go in (_rescore, _retest):
                with pytest.raises(JobError, match="采集后的打分.*还没做完"):
                    go()
                refused.append(1)
    model.on_call = click
    _run()
    assert len(refused) == 2 and _status(jid) == "done"


def test_rescoring_goes_on_after_the_worker_is_killed(model, clock):
    _add(["推荐星澜。"] * 4)
    jid = _rescore()

    def die():
        if model.calls == 5:
            raise Killed
    model.on_call = die
    with pytest.raises(Killed):
        _run("w1")
    assert len(_scored()) == 2 and store.get_job(jid)["score_done"] == 2
    model.on_call = lambda: None
    assert not worker.work_once("w2")  # 租约没过期，不抢
    clock.now += store.LEASE + timedelta(seconds=1)
    _run("w2")
    assert _status(jid) == "done" and model.calls == 5 + 4  # 打好的两条不再打
    assert col("report_runs").count_documents({}) == 1
    assert [r["status"] for r in col("eval_runs").find()] == ["finished"]  # 还是原来那次运行，不多记一次


def test_scoring_can_be_cancelled_halfway(model, alerts, clock):
    _add(["推荐星澜。"] * 5)
    jid = _rescore()

    def cancel():
        if model.calls == 3:
            store.cancel(jid, OPERATOR)
    model.on_call = cancel
    _run()
    assert _status(jid) == "cancelled" and len(_scored()) == 2  # 正在打的那条打完就停，打好的留着
    assert not col("report_runs").count_documents({}) and not alerts
    assert [r["status"] for r in col("eval_runs").find()] == ["cancelled"]
    model.on_call = lambda: None
    _rescore()
    _run()
    assert len(_scored()) == 5 and col("report_runs").count_documents({}) == 1


def test_cancelling_during_an_outage_does_not_use_up_the_tries(model, clock):
    """模型卡住、还没到自动停下时，人等不及会取消再点。来回几次，恢复以后这几条仍然要能补上。"""
    _add(["推荐星澜，卡住。"] * 4)
    model.down = ("卡住",)
    for _ in range(4):
        jid, start = _rescore(), model.calls
        model.on_call = lambda jid=jid, start=start: model.calls == start + 4 and store.cancel(jid, OPERATOR)  # 第二条打到一半
        _run()
        assert _status(jid) == "cancelled" and len(_scored()) == 2
    model.down, model.on_call = (), lambda: None
    _rescore()
    _run()
    assert list(_scored().values()) == [True] * 4


def test_stale_worker_stops_when_another_took_over(model, clock):
    """进程卡了太久，任务已经由别的进程接手：它醒来后不能接着打，也不能改任务状态。"""
    _add(["推荐星澜。"] * 5)
    jid = _rescore()

    def taken_over():
        if model.calls == 3:
            clock.now += store.LEASE + timedelta(seconds=1)
            assert store.claim_finish(jid, "w2")
    model.on_call = taken_over
    assert worker.work_once("w1")
    assert _status(jid) == "running" and store.get_job(jid)["lease_owner"] == "w2"
    assert len(_scored()) == 2 and not col("report_runs").count_documents({})
    assert col("eval_runs").find_one()["status"] == "running"


def test_scoring_cannot_be_paused(clock):
    _add(["推荐星澜。"])
    jid = _rescore()
    with pytest.raises(JobError, match="不能暂停"):
        store.pause(jid, "manual", OPERATOR)
    assert _status(jid) == "queued"


def test_round_being_rescored_still_counts_as_collected(model, clock):
    """重新打分的任务也记着轮次，不能让人以为这一轮还没采完，或者取消了。"""
    _add(["推荐星澜。"], rnd=1)
    _add(["推荐星澜。"], rnd=2)
    jid = _rescore()
    assert finished_rounds("formal", API, PID) == [1, 2]
    store.cancel(jid, OPERATOR)
    assert finished_rounds("formal", API, PID) == [1, 2]
    assert latest_round("formal", API, PID) == 2


def test_rescoring_an_old_round_does_not_use_up_this_round(model, clock):
    """单轮次数按几个平台最近的一轮合计：重新打一个很久以前的轮次，不能把它当成刚采的。"""
    _add(["推荐星澜。"])
    col("collect_jobs").insert_one({"job_id": "cj-old", "status": "done", "product_id": PID, "platform": API, "asked": 200,
                                    "total": 200, "question_set_version": "formal", "collect_round": 1,
                                    "confirmed_at": clock.now - timedelta(days=60)})
    _rescore()
    assert quota.asked_before(store.create_draft("formal", "qwen_api", product_id=PID, repeats=1), planned=True) == 0


def test_rescoring_that_cannot_reach_the_model_is_alerted(model, alerts, clock):
    _add(["推荐星澜。"] * 2 + ["推荐星澜，卡住。"] * 6)
    model.down = ("卡住",)
    jid = _rescore()
    _run()
    job = store.get_job(jid)
    assert job["status"] == "failed" and "模型服务没有回应" in job["error"]
    assert len(alerts) == 1 and "重新打分" in alerts[0][1] and "已打分 4/8" in alerts[0][2]
    model.down = ()
    jid = _rescore()
    _run()
    assert _status(jid) == "done" and list(_scored().values()) == [True] * 8


def test_rescoring_a_deleted_brand_is_cancelled(model, alerts, clock):
    _add(["推荐星澜。"])
    jid = _rescore()
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": clock.now}})
    _run()
    assert (_status(jid), store.get_job(jid)["error"]) == ("cancelled", "品牌已经被删除") and not alerts


# ---- 页面上的两个按钮 ----
@pytest.fixture()
def client(model, clock):
    from backend.app import app
    with TestClient(app) as c:
        token = c.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


@pytest.mark.parametrize("path, kind, results", [("/api/reports", "rescore", "/api/reports"),
                                                 ("/api/retest", "retest", "/api/comparisons")])
def test_button_only_queues_and_a_second_click_is_refused(client, model, path, kind, results):
    _add(["推荐星澜。"] * 2, rnd=1)
    _add(["推荐星澜。"] * 2, rnd=2)
    at = {"platform": API, "product_id": PID}
    r = client.post(path, params=at)
    assert r.status_code == 200 and model.calls == 0
    assert (r.json()["kind"], r.json()["status"], r.json()["collect_round"]) == (kind, "queued", 2)
    again = client.post(path, params=at)
    assert again.status_code == 409 and "还没做完" in again.json()["detail"]
    assert client.get(results, params=at).json() == []

    [job] = client.get("/api/runs/current", params=at).json()["jobs"]
    assert (job["kind"], job["score_done"], job["score_total"]) == (kind, None, None)
    _run()
    cur = client.get("/api/runs/current", params=at).json()
    assert [(j["status"], j["score_done"], j["score_total"]) for j in cur["jobs"]] == [("done", 4, 4)]
    assert cur["current"] is None  # 「最近一次运行」只看采集
    assert len(client.get(results, params=at).json()) == 1
    assert {a["action"] for a in col("audit_logs").find()} & {"create_internal_report", "create_comparison"}


def test_scoring_job_can_be_cancelled_from_the_page(client):
    _add(["推荐星澜。"])
    jid = client.post("/api/reports", params={"platform": API, "product_id": PID}).json()["job_id"]
    assert client.post(f"/api/runs/jobs/{jid}/pause").status_code == 409
    assert client.post(f"/api/runs/jobs/{jid}/cancel").json()["status"] == "cancelled"


@pytest.mark.parametrize("path", ["/api/reports", "/api/retest"])
def test_nothing_to_score_is_told_at_once(client, path):
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    r = client.post(path, params={"platform": API, "product_id": PID})
    assert r.status_code == 409 and "采" in r.json()["detail"]
    assert not col("collect_jobs").count_documents({})


# ---- 还在网页请求里等模型的几处 ----
@pytest.mark.parametrize("path, asks", [(f"/api/content/generate?gap_id=g1&product_id={PID}", 0),  # 写稿只排队，在后台写
                                        (f"/api/content/patch?gap_id=g1&product_id={PID}", 1), ("/api/gaps/g1/cause", 1)])
def test_page_requests_end_before_nginx_gives_up(client, monkeypatch, path, asks):
    """模型卡住时，也要在 nginx 断开之前把「再点一次」告诉人。"""
    _add(["云岫不错。"])
    col("eval_snapshots").update_one({"_id": "s1-0"}, {"$set": {"cited_urls": ["https://media.example/a"]}})
    col("questions").update_one({"question_id": "q0"}, {"$set": {"text": "星澜 A1 售价多少"}})
    add_fact("星澜", "星澜 A1 售价 299 元", "price", "手册", product_id=PID)
    col("gap_reports").insert_one({
        "report_id": "g1", "question_id": "q0", "product_id": PID, "question_set_version": "formal", "platform": API,
        "snapshot_id": "s1-0", "collect_round": 1, "own_page": {"url": "https://x.example/p", "title": "星澜", "summary": "", "paragraphs": ["星澜 A1 很好。"]},
        "cause": {"stage": "answer", "reason": "missing_info", "evidence": [{"need": "售价", "quote": "星澜 A1 售价 299 元"}]}})
    page = "<title>标题</title>" + "<p>星澜 A1 是一款台灯，这里介绍它的外观、用料和使用方法。</p>" * 9
    monkeypatch.setattr("geo.diagnosis.cause.fetch_page", lambda url: Page(url, 200, page.encode()))
    waits = []

    def stuck(timeout):
        waits.append(timeout)
        raise httpx.ReadTimeout("超时")
    monkeypatch.setattr(llm_client, "_client", stuck)
    r = client.post(path, json={"own_url": "https://x.example/p"})
    assert r.status_code == 200, r.text
    nginx = (Path(__file__).resolve().parents[1] / "frontend/nginx.conf").read_text(encoding="utf-8")
    assert len(waits) == asks and sum(waits) + MAX_SECONDS < int(re.search(r"proxy_read_timeout (\d+)s", nginx)[1]) - 60
    assert all(w < 300 for w in waits)  # 300 秒只给后台打分、写稿和考试用


# ---- 考试 ----
GOLD = {"mentioned": True, "recommend": "recommend", "rank": None, "facts": []}


def _exam(monkeypatch, dead, n=40, workers=1, split="practice"):
    """dead 里的题碰到模型服务断开。返回 (成绩, 真的考了的题)。"""
    def handler(request):
        if json.loads(request.content)["messages"][1]["content"] in dead:
            raise httpx.ConnectError("拒绝连接")
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    monkeypatch.setattr(llm_client, "_client", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))
    asked = []

    def system(item, facts):
        asked.append(item["item_id"])
        with contextlib.suppress(llm_client.LLMError):
            llm_client.complete_json("s", item["item_id"])
        return GOLD
    items = [{"item_id": f"i{i}", "source": "real", "split": split, "group": f"g{i}", "question": "问", "answer": "答",
              "brand": "星澜", "facts_version": None} for i in range(n)]
    run = run_exam(items, {i["item_id"]: GOLD for i in items}, {}, system,
                   {"set": split, "llm": "on", "model": "m", "label_source": {"ai": 0, "human": n}}, workers=workers)
    return run, asked


@pytest.mark.parametrize("workers", [1, 4])
def test_exam_ends_early_when_the_result_cannot_count_anyway(monkeypatch, workers):
    """超过 5% 的题碰到服务问题，这次成绩已经不算数，不用再等剩下的。"""
    run, asked = _exam(monkeypatch, {f"i{i}" for i in range(40)}, workers=workers)
    assert 3 <= len(asked) <= 3 + workers and run["skipped"] == 40 - len(asked)
    assert run["no_service"] == len(asked)  # 没考的题没有碰到服务，不算在里面
    assert run["points"]["mention"]["items"]["right"] == len(asked)
    assert run["points"]["mention"]["items"]["unavailable"] == run["skipped"]
    assert run["errors"] == 0 and "没有考" in run["answers"]["i39"]["error"]
    gate = check_release(run, None)
    assert not gate.ok and "不算数" in gate.reasons[0]


@pytest.mark.parametrize("workers", [1, 4])
def test_exam_finishes_when_only_a_few_items_were_hit(monkeypatch, workers):
    run, asked = _exam(monkeypatch, {"i0", "i7"}, workers=workers)
    assert len(asked) == 40 and (run["no_service"], run["skipped"]) == (2, 0)
    assert check_release(run, None).ok


def test_sealed_exam_that_ended_early_still_shows_only_totals(monkeypatch):
    run, _ = _exam(monkeypatch, {f"i{i}" for i in range(40)}, split="sealed")
    assert run["skipped"] == 37 and "answers" not in run and "status" not in run
