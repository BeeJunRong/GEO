"""模型服务卡住或断开时，打分和考试都要很快停下、说清楚，恢复以后能接着做。品牌和回答都是虚构的。"""
from __future__ import annotations

import contextlib
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from geo.db import col
from geo.evalset.gate import check_release
from geo.evalset.runner import run_exam
from geo.jobs import store, worker
from geo.llm import client as llm_client
from geo.pipeline.run import ModelDown, _score_step
from geo.scheduler.retest import run_retest
from geo.scoring import r4
from geo.scoring.persist import unmeasured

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
    from geo.collector import api_engines
    from geo.collector.answers import Answer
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
