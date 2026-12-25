"""1.1 第二阶段验收（AC08–AC13）：有效回答、策略分开算、共同题、下钻、引用四态、来源变化。品牌、问题和回答都是虚构的。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from backend.app import app
from geo.analysis.compare import compare_rounds
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.collector import api_engines
from geo.collector.answers import Answer, CollectError
from geo.db import col
from geo.jobs import store, worker
from geo.report import client, effect, generator, metrics, rivals, sources
from geo.scoring.r4 import RULE_VERSION
from geo.work import topics

PID, API_P, AT = "p-11", "deepseek_api", datetime(2026, 12, 1, tzinfo=timezone.utc)
A, B, C = "https://jia.example/1", "https://yi.example/1", "https://bing.example/1"


def ask_question(qid, text=None, **more):
    col("questions").insert_one({"question_id": qid, "text": text or f"虚构问题 {qid}", "question_set_version": "formal", "frozen": True, "product_id": PID,
                                 "intent_layer": "A", "contains_brand_word": False, "strategy": "natural", **more})


def put(qid, hit=False, *, no=1, repeat=1, platform=API_P, urls=(), status="ok", rank=1, category="first", text=None, pid=PID, **more):
    q = col("questions").find_one({"question_id": qid}) or {}
    sid = ObjectId()
    body = text or ("星澜不错，云杉也行" if hit else "云杉不错")
    col("eval_snapshots").insert_one({
        "_id": sid, "question_id": qid, "question_set_version": "formal", "product_id": pid, "platform": platform,
        "collect_path": "official_api" if platform.endswith("_api") else "c_web", "scoring_eligible": True, "is_sample": False,
        "collect_round": no, "repeat_idx": repeat, "raw_answer_full": body, "collected_at": AT + timedelta(days=7 * no),
        "cited_urls": list(urls), "cited_urls_status": status, "question_text": q.get("text"), "strategy": q.get("strategy"), **more})
    dims = {"mention": {"score": float(hit), "weight": .35, "evidence": "e"}, "rank_pr": {"score": float(hit), "weight": .25, "rank": rank if hit else 0, "order": []},
            "recommend": {"score": 0.7 if hit else 0, "weight": .25, "category": category if hit else "not_mentioned"}}
    col("scores").insert_one({"snapshot_id": sid, "product_id": pid, "platform": platform, "rule_version": RULE_VERSION, "dimensions": dims, "rank_status": "ok",
                              "recommend_status": "ok", "acc_status": "ok", "acc_items": [], "total_score": 0.5, "computed_at": AT})
    return str(sid)


def round_job(no, scope="standard", total=None, platform=API_P, status="done", **more):
    col("collect_jobs").insert_one({"job_id": f"cj-{platform}-{no}", "platform": platform, "question_set_version": "formal", "product_id": PID, "collect_round": no,
                                    "scope": scope, "status": status, "repeats": 3, "total": total or 0, "asked": total or 0, "failed_asks": 0, "confirmed_at": AT, "created_at": AT + timedelta(days=no), **more})


@pytest.fixture(autouse=True)
def brand(monkeypatch):
    col("products").insert_many([{"product_id": PID, "name": "星澜", "rivals": [{"name": "云杉", "aliases": [], "domains": []}]}, {"product_id": "p-b", "name": "青禾"}])
    for name, role, products in (("op", "operator", [PID]), ("other", "operator", ["p-b"])):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": products, "password_hash": hash_password("pw")})
    monkeypatch.setattr(api_engines, "_post", lambda *a: pytest.fail("不能访问上游"))


@pytest.fixture
def api():
    with TestClient(app) as c:
        def call(method, path, user="op", **kw):
            token = sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def seen(api, more="", platform=API_P):
    return next(p for p in api("GET", f"/visibility?product_id={PID}{more}").json()["platforms"] if p["platform"] == platform)


# ---- AC08 有效回答 ----
@pytest.mark.parametrize("replies,k,n,done", [
    (["星澜不错，还是星澜好", "云杉不错", CollectError("timeout")], 1, 2, 2),
    ([CollectError("timeout")] * 3, 0, 0, 0)])
def test_ac08_only_answers_we_got_are_counted(api, monkeypatch, replies, k, n, done):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key-for-test")
    ask_question("q1")
    asked = []

    def ask(platform, question, **kw):
        asked.append(question)
        reply = replies[len(asked) - 1]
        if isinstance(reply, Exception):
            raise reply
        return Answer(text=reply, model="m", cited_urls_status="ok")
    monkeypatch.setattr(api_engines, "ask", ask)
    store.confirm(store.create_draft("formal", API_P, product_id=PID)["job_id"], None)
    while worker.work_once("w"):
        pass
    assert len(asked) == 3  # 没有第 4 次
    [r] = seen(api)["rounds"]
    assert (r["mention"]["k"], r["mention"]["n"]) == (k, n)
    assert r["completion"] == {"planned": 3, "answers": done, "failed": 3 - done}


# ---- AC09 策略与品牌隔离 ----
def mixed(no=1):
    for qid, more in (("q1", {}), ("g1", {"contains_brand_word": True, "intent_layer": "G"}), ("s1", {"strategy": "scenario"}), ("t1", {"strategy": "structured"})):
        if not col("questions").find_one({"question_id": qid}):
            ask_question(qid, **more)
    put("q1", True, no=no), put("q1", False, no=no, repeat=2)
    for qid in ("g1", "s1", "t1"):
        put(qid, True, no=no)


def test_ac09_main_rate_has_only_plain_questions(api):
    mixed()
    [r] = seen(api)["rounds"]
    assert (r["mention"]["k"], r["mention"]["n"]) == (1, 2)
    assert {s: (v["k"], v["n"]) for s, v in r["by_strategy"].items()} == {"natural": (1, 2), "scenario": (1, 1), "structured": (1, 1)}


def test_ac09_reports_and_comparisons_use_the_same_main_rate():
    mixed(1), mixed(2)
    rows = generator.collect_run_data("formal", API_P, product_id=PID, collect_round=1)
    s = generator.build_report_summary(rows)
    assert (s["k"], s["n"], s["branded"]["n"]) == (1, 2, 1)
    assert (s["scenario"]["k"], s["scenario"]["n"], s["structured"]["n"]) == (1, 1, 1)
    counts = generator.question_counts("formal", PID, rows)
    assert counts == {"natural": 1, "branded": 1, "scenario": 1, "structured": 1}
    page = generator.render_html(rows, "zh", "星澜", False, counts, 1)
    assert "消费者场景" in page and "结构化提问" in page
    page, s = client.render(rows, brand="星澜", words=["星澜"], exclude=[], platform=API_P, collect_round=1, total_questions=1, own_sites=set(), reviewed=[])
    assert (s["k"], s["n"]) == (1, 2) and "消费者场景" in page
    c = compare_rounds("formal", API_P, 2, 1, product_id=PID, save=False)
    assert (c["cur"]["k"], c["cur"]["n"], c["cur"]["branded"]["n"]) == (1, 2, 1)
    [p] = [p for p in rivals.overview("formal", PID)["platforms"] if p["platform"] == API_P]
    assert p["asked"] == 2
    row = {r["question_id"]: r for r in topics.matrix("formal", PID)["rows"]}
    assert (row["q1"]["mentioned"], row["q1"]["asked"]) == (1, 2) and (row["s1"]["mentioned"], row["s1"]["asked"]) == (1, 1)


def test_ac09_published_effect_ignores_other_strategies():
    mixed(1), mixed(2)
    rounds = effect._rounds("formal", API_P, PID)
    got = effect._change(API_P, rounds, ["q1", "s1", "t1"], set(), AT + timedelta(days=8))
    assert got["cur"]["n"] == 2


def test_strategy_is_what_it_was_when_asked(api):
    """题库里后来改了策略或者问法，以前的回答照当时的算。"""
    ask_question("s1", strategy="scenario")
    put("s1", True)
    col("questions").update_one({"question_id": "s1"}, {"$set": {"strategy": "natural", "text": "改过的问法"}})
    [r] = seen(api)["rounds"]
    assert r["mention"]["n"] == 0 and r["by_strategy"]["scenario"]["n"] == 1
    assert api("GET", f"/answers?product_id={PID}").json()["items"][0]["question"] == "虚构问题 s1"


# ---- AC10 共同题趋势 ----
def two_rounds():
    """第 1 轮重点 15 题，第 2 轮全量 25 题，中间改写了第 1 题。"""
    for i in range(1, 26):
        ask_question(f"q{i}", **({"is_fixed": True} if i <= 11 else {"is_control": True} if i <= 15 else {}))
    for i in range(1, 16):
        for k in range(3):
            put(f"q{i}", i <= 11, no=1, repeat=k + 1)
    round_job(1, "priority", 45)
    col("questions").update_one({"question_id": "q1"}, {"$set": {"text": "改写过的第 1 题"}})
    for i in range(1, 26):
        for k in range(3):
            put(f"q{i}", k == 0 and i <= 11, no=2, repeat=k + 1)
    round_job(2, "standard", 75)


def test_ac10_common_questions_leave_out_the_rewritten_one(api):
    two_rounds()
    rounds = seen(api)["rounds"]
    assert [(r["scope"], r["mention"]["n"]) for r in rounds] == [("priority", 45), ("standard", 75)]
    p = seen(api, f"&common=true&platform={API_P}&rounds=1&rounds=2")
    assert p["common_questions"] == 14 and [r["mention"]["n"] for r in p["rounds"]] == [42, 42]
    got = api("GET", f"/visibility/pair?product_id={PID}&platform={API_P}&base=1&cur=2").json()
    assert (got["common_questions"], got["rewritten"]) == (14, 1)
    assert (got["base"]["k"], got["base"]["n"], got["cur"]["k"], got["cur"]["n"]) == (30, 30, 10, 30)
    assert got["control"]["base"]["n"] == 12 and got["conclusion"]["status"] == "changed"
    samples = api("GET", f"/visibility/samples?product_id={PID}&platform={API_P}&collect_round=2&metric=mention&common=true&rounds=1&rounds=2").json()
    assert (samples["k"], samples["n"]) == (p["rounds"][1]["mention"]["k"], 42)


def test_ac10_chosen_rounds_only(api):
    two_rounds()
    for i in (1, 2):
        put(f"q{i}", True, no=3)
    p = seen(api, f"&common=true&platform={API_P}&rounds=2&rounds=3")
    assert [r["collect_round"] for r in p["rounds"]] == [2, 3] and p["common_questions"] == 2


@pytest.mark.parametrize("target,control", [(3, 12), (12, 3)])
def test_ac10_too_few_answers_means_no_conclusion(target, control):
    ask_question("q1", is_fixed=True), ask_question("c1", is_control=True)
    for no in (1, 2):
        for i in range(target):
            put("q1", no == 1, no=no, repeat=i + 1)
        for i in range(control):
            put("c1", False, no=no, repeat=i + 1)
    got = compare_rounds("formal", API_P, 2, 1, product_id=PID, save=False)["conclusion"]
    assert got["status"] == "too_few" and "10 条" in got["text"]


def test_few_answers_and_changed_repeats_are_pointed_out(api):
    ask_question("q1")
    put("q1", True, no=1), put("q1", True, no=2)
    round_job(1, total=5), round_job(2, total=3)
    col("collect_jobs").update_one({"collect_round": 1}, {"$set": {"repeats": 5}})
    rounds = seen(api)["rounds"]
    assert [(r["few"], r["repeats"]) for r in rounds] == [(True, 5), (True, 3)]


# ---- AC11 原文与权限 ----
def test_ac11_history_and_samples_lead_to_the_answer(api):
    ask_question("q1"), ask_question("s1", strategy="scenario")
    sid = put("q1", True)
    round_job(1, total=2)
    base = {"job_id": f"cj-{API_P}-1", "product_id": PID, "platform": API_P, "question_set_version": "formal", "collect_round": 1}
    col("eval_snapshots").update_one({"_id": ObjectId(sid)}, {"$set": {"task_id": "t1"}})
    col("collect_tasks").insert_many([
        {**base, "task_id": "t1", "question_id": "q1", "text": "虚构问题 q1", "strategy": "natural", "repeat_idx": 1, "seq": 0, "status": "done", "finished_at": AT, "elapsed_s": 3.2, "cost": 0.01},
        {**base, "task_id": "t2", "question_id": "s1", "text": "虚构问题 s1", "strategy": "scenario", "repeat_idx": 1, "seq": 1, "status": "failed", "error": "timeout", "finished_at": AT}])
    [job] = api("GET", f"/runs/history?product_id={PID}").json()["jobs"]
    path = f"/runs/history/{job['job_id']}?product_id={PID}"
    ok, bad = api("GET", path).json()["tasks"]
    assert ok["snapshot_id"] == sid and ok["finished_at"] and (ok["elapsed_s"], ok["cost"], ok["strategy"]) == (3.2, 0.01, "natural")
    assert bad["error"] == "timeout" and "没有回答" in bad["reason"] and bad["snapshot_id"] is None
    got = api("GET", f"/visibility/samples?product_id={PID}&platform={API_P}&collect_round=1&metric=mention").json()
    assert got["items"][0]["id"] == sid and got["items"][0]["collected_at"]
    for p in (path, f"/runs/history?product_id={PID}", f"/visibility/samples?product_id={PID}&platform={API_P}&collect_round=1&metric=mention", f"/answers/{sid}",
              f"/visibility/pair?product_id={PID}&platform={API_P}&base=1&cur=1", f"/visibility?product_id={PID}"):
        assert api("GET", p, "other").status_code == 403, p


# ---- AC12 引用四态 ----
def test_ac12_four_states(api):
    ask_question("q1")
    put("q1", urls=[A]), put("q1", repeat=2), put("q1", repeat=3, status="unavailable")
    items = api("GET", f"/answers?product_id={PID}&platform={API_P}").json()["items"]
    assert [i["citation_state"] for i in items] == ["cited", "none", "missing"]
    put("q1", platform="qwen_api", urls=[A])
    assert api("GET", f"/answers?product_id={PID}&platform=qwen_api").json()["items"][0]["citation_state"] == "unsupported"
    [q] = sources.resident_sites(metrics.rows_of("formal", API_P, 1, PID))
    assert (q["asked"], q["judged"], q["sites"]) == (2, False, [])


# ---- AC13 来源变化 ----
def pair_sources(api, base=1, cur=2):
    return api("GET", f"/visibility/pair?product_id={PID}&platform={API_P}&base={base}&cur={cur}").json()["sources"]


def test_ac13_new_gone_and_kept(api):
    ask_question("q1"), ask_question("q2", "原来的问法")
    first = put("q1", no=1, urls=[A, B])
    second = put("q1", no=2, urls=[B, C])
    put("q2", no=1, urls=["https://old.example/"])
    col("questions").update_one({"question_id": "q2"}, {"$set": {"text": "改写过"}})
    put("q2", no=2, urls=["https://new.example/"])
    put("q1", no=2, platform="doubao_api", urls=["https://other.example/"])
    got = pair_sources(api)
    assert {k: [s["site"] for s in got[k]] for k in ("added", "gone", "kept", "unsure")} == {"added": ["bing.example"], "gone": ["jia.example"], "kept": ["yi.example"], "unsure": []}
    assert got["gone"][0]["base"] == [first] and got["added"][0]["cur"] == [second] and got["kind"] == "cited"


@pytest.mark.parametrize("answers", [[("unavailable", ())], [("ok", (B,)), ("unavailable", ())]])
def test_ac13_missing_evidence_is_not_gone(api, answers):
    ask_question("q1")
    put("q1", no=1, urls=[A, B])
    for i, (status, urls) in enumerate(answers):
        put("q1", no=2, repeat=i + 1, status=status, urls=urls)
    got = pair_sources(api)
    assert got["gone"] == [] and "jia.example" in [s["site"] for s in got["unsure"]]


def test_ac13_searched_is_not_called_cited(api):
    ask_question("q1")
    put("q1", no=1, platform="qwen_api", urls=[A]), put("q1", no=2, platform="qwen_api", urls=[A])
    got = api("GET", f"/visibility/pair?product_id={PID}&platform=qwen_api&base=1&cur=2").json()
    assert got["sources"]["kind"] == "searched"


def test_period_report_skips_rewritten_questions():
    from geo.report import period
    ask_question("q1"), ask_question("q2")
    for q in ("q1", "q2"):
        put(q, True, no=1)
    col("questions").update_one({"question_id": "q2"}, {"$set": {"text": "改写过"}})
    for q in ("q1", "q2"):
        put(q, False, no=2)
    got = period.compare(API_P, PID, AT + timedelta(days=10), AT + timedelta(days=20))
    assert (got["common"]["n"], got["was"]["n"], got["now"]["n"]) == (1, 1, 2)
