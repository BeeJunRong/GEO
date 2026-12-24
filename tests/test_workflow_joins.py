"""几个功能块接起来的地方：上一步出了岔子，下一步要接得住，页面上也要有路可走。品牌和数字都是虚构的。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.content import generator
from geo.db import col
from geo.facts.ai_review import apply_review
from geo.facts.store import add_fact
from geo.jobs import worker
from geo.llm.client import LLMError
from geo.report import generator as report
from geo.scheduler.retest import run_retest
from geo.scoring import extract
from geo.scoring.persist import MAX_TRIES, load_scoring_inputs, needs_scoring, score_and_store

PID, BRAND = "p-join", "星澜"
P = {"product_id": PID}


@pytest.fixture(autouse=True)
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "REPORT_DIR", tmp_path)
    col("products").insert_one({"name": BRAND, "match": {"names": [BRAND]}, **P})
    col("questions").insert_one({"question_id": "q1", "text": "星澜 A1 多少钱", "question_set_version": "formal",
                                 "frozen": True, "contains_brand_word": True, **P})


@pytest.fixture()
def api():
    for name, role in (("boss", "admin"), ("fr", "fact_reviewer"), ("ed", "editor"), ("op", "operator")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": [PID]})
    with TestClient(app) as c:
        def call(method, path, user="boss", **kw):
            token = sessions.create_session({"user_id": user})
            return c.request(method, f"/api{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def _imported(fact, fid):
    """从资料导入、还没确认的事实：类型一律是 claim。"""
    col("brand_facts").insert_one({"fact_id": fid, "entity": BRAND, "fact": fact, "fact_type": "claim", "confirmed": False,
                                   "source_url": "doc://手册.docx#para1", "conflict_flag": False, **P})
    return fid


def _flags():
    return {f["fact_id"]: f["conflict_flag"] for f in col("brand_facts").find()}


# ---- 导入的事实确认时要查冲突 ----
@pytest.mark.parametrize("at_once", [True, False])
def test_confirming_imported_facts_checks_conflicts(api, at_once):
    _imported("星澜 A1 售价 299 元", "f1")
    _imported("星澜 A1 售价 259 元", "f2")
    _imported("星澜 A1 容量 30ml", "f3")   # 说的不是同一件事
    _imported("星澜 A2 售价 499 元", "f4")  # 也不是同一个产品
    if at_once:
        assert api("POST", f"/facts/confirm_all?product_id={PID}", "fr").json()["confirmed"] == 4
    else:
        for fid in ("f1", "f2", "f3", "f4"):
            assert api("POST", f"/facts/{fid}/confirm", "fr").status_code == 200
    assert _flags() == {"f1": False, "f2": True, "f3": False, "f4": False}
    assert not col("brand_facts").count_documents({"confirmed": False})


def test_keeping_an_unconfirmed_fact_checks_conflicts_once(api):
    add_fact(BRAND, "星澜 A1 售价 299 元", "price", "手册", **P)
    _imported("星澜 A1 售价 259 元", "f2")
    assert api("POST", "/facts/f2/review", "fr").json()["conflict_flag"] is True   # 之前没人知道有冲突
    assert api("POST", "/facts/f2/review", "fr").json()["conflict_flag"] is False  # 看到了还要留，就两条都留


@pytest.mark.parametrize("bad", [{"fact": " "}, {"source_url": ""}, {"fact_type": "别的"}])
def test_wrong_fact_says_what_is_wrong(api, bad):
    r = api("POST", "/facts", params=P, json={"fact": "星澜 A1 售价 299 元。", "fact_type": "price", "source_url": "手册"} | bad)
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


def test_manual_fact_is_compared_with_imported_ones():
    _imported("星澜 A1 售价 299 元", "f1")
    assert add_fact(BRAND, "星澜 A1 售价 199 元", "price", "手册", **P)["conflict_flag"] is False  # 没确认的不算
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"confirmed": True}})
    assert add_fact(BRAND, "星澜 A1 售价 189 元", "price", "手册", **P)["conflict_flag"] is True


def test_ai_review_checks_conflicts_too():
    add_fact(BRAND, "星澜 A1 售价 299 元", "price", "手册", **P)
    _imported("星澜 A1 售价 259 元", "f2")
    apply_review(PID, [{"fact_id": "f2", "fact": "星澜 A1 售价 259 元", "keep": True}], ["m"])
    f = col("brand_facts").find_one({"fact_id": "f2"})
    assert (f["confirmed"], f["conflict_flag"]) == (True, True)


def test_conflict_shows_the_other_fact_until_someone_decides(api):
    old = add_fact(BRAND, "星澜 A1 售价 299 元", "price", "手册", **P)["fact_id"]
    new = add_fact(BRAND, "星澜 A1 售价 259 元", "price", "手册", **P)["fact_id"]

    def rows():
        return {f["fact_id"]: f.get("conflicts") for f in api("GET", f"/facts?product_id={PID}", "fr").json()}
    assert rows() == {old: None, new: [{"fact_id": old, "fact": "星澜 A1 售价 299 元"}]}
    assert api("POST", f"/facts/resolve?fact_id={old}&keep_id={new}", "fr").status_code == 200
    assert rows() == {old: None, new: None}


# ---- 引用的事实改了，审核要重做 ----
@pytest.mark.parametrize("change", ["改价格", "删掉"])
def test_changed_fact_needs_another_review(api, change):
    fid = add_fact(BRAND, "星澜 A1 售价 299 元", "price", "手册", **P)["fact_id"]
    col("content_drafts").insert_one({"draft_id": "d1", "status": "approved", "title": "价格", "summary": "", "used_fact_ids": [fid],
                                      "body_paragraphs": ["星澜 A1 售价 299 元"], **P})

    def review(kind, who):
        return api("POST", "/content/drafts/d1/review", who, json={"kind": kind, "ok": True, "rev": 1}).json()["publishable"]
    assert review("fact", "fr") is False and review("editor", "ed") is True
    if change == "改价格":
        assert api("PUT", f"/facts/{fid}", "fr", json={"fact": "星澜 A1 售价 199 元"}).status_code == 200
    else:
        assert api("DELETE", f"/facts/{fid}", "fr").status_code == 200
    d = api("GET", "/content/drafts/d1", "ed").json()
    assert d["publishable"] is False and "引用的事实" in d["block"]
    r = api("POST", "/publish", "ed", json={"draft_id": "d1", "channel": "官网", "published_url": "https://xinglan.example/a", "owner": "运营"})
    assert r.status_code == 409, r.text
    assert review("editor", "ed") is False  # 只有事实审核能解开
    assert review("fact", "fr") is True


# ---- 不用重新采集，也能重新打分、出报表 ----
def _snap(sid="s1", rnd=1, text="推荐星澜。"):
    col("eval_snapshots").insert_one({
        "_id": sid, "question_id": "q1", "question_set_version": "formal", "platform": "deepseek_api", "collect_round": rnd,
        "collect_path": "official_api", "scoring_eligible": True, "is_sample": False, "raw_answer_full": text,
        "collected_at": datetime(2026, 12, 21, tzinfo=timezone.utc), "cited_urls": [], "model_or_product_version": "x",
        "collect_method": "t", "repeat_idx": 1, **P})
    return col("eval_snapshots").find_one({"_id": sid})


def test_report_can_be_made_again_without_asking(api):
    url = f"/reports?platform=deepseek_api&product_id={PID}"
    r = api("POST", url, "op")
    assert r.status_code == 409 and "采集" in r.json()["detail"]
    _snap()
    col("eval_runs").insert_one({"eval_run_id": "er-1", "question_set_version": "formal", "platform": "deepseek_api", "status": "failed",
                                 "collect_round": 1, "chain": ["collect", "score", "diagnose", "report"], "started_at": datetime(2026, 12, 21), **P})
    r = api("POST", url, "op")
    assert r.status_code == 200, r.text
    assert worker.work_once("w1")  # 网页只排队，由执行进程去做
    assert col("scores").count_documents(P) == 1 and col("diagnose_runs").find_one(P)["status"] == "finished"
    assert len(api("GET", f"/reports?product_id={PID}", "op").json()) == 1
    # 这次没有采集，「监测 › 采集」显示的还是上次采集
    assert api("GET", f"/runs/current?product_id={PID}", "op").json()["current"]["eval_run_id"] == "er-1"


def test_half_collected_round_gets_no_report(api):
    _snap()
    col("collect_jobs").insert_one({"job_id": "j1", "question_set_version": "formal", "platform": "deepseek_api", "status": "cancelled",
                                    "collect_round": 1, **P})
    assert api("POST", f"/reports?platform=deepseek_api&product_id={PID}", "op").status_code == 409


# ---- 模型地址只在设置页填过 ----
def test_scoring_uses_the_model_from_the_settings_page(monkeypatch):
    monkeypatch.setattr(extract, "extract_from_answer", lambda *a, **k: {"brands": [BRAND], "facts": []})
    monkeypatch.setattr(extract, "ask_json", lambda *a, **k: {"category": "neutral", "basis": BRAND})
    snap = _snap()
    word, facts, match = load_scoring_inputs(PID)

    def score():
        score_and_store(snap, word, facts, brand_match=match)
        return col("scores").find_one({"snapshot_id": "s1"})
    for _ in range(MAX_TRIES + 1):
        off = score()
    assert (off["llm_mode"], off["rank_status"], off["tries"]) == ("off", "unavailable", 0)
    assert not needs_scoring(snap, off, off["match_key"])  # 还是没有模型，再打也一样
    col("settings").insert_one({"_id": "llm", "base_url": "http://127.0.0.1:1/v1", "model": "m"})
    assert needs_scoring(snap, off, off["match_key"])
    on = score()
    assert (on["llm_mode"], on["rank_status"], on["tries"]) == ("on", "ok", 1)


# ---- 复测先采一轮时，采的就是要比的平台 ----
def test_retest_collects_on_the_chosen_platform(monkeypatch):
    _snap()
    asked = []

    def collect(version, platform, *, product_id, collect_round, **kw):
        asked.append((version, platform, product_id, collect_round))
        _snap("s2", collect_round)
    monkeypatch.setattr("geo.jobs.worker.collect_now", collect)
    res = run_retest("formal", "deepseek_api", do_collect=True, product_id=PID)
    assert asked == [("formal", "deepseek_api", PID, 2)]
    assert (res["base_round"], res["cur_round"]) == (1, 2)


# ---- 模型没写成，不等于缺事实 ----
@pytest.mark.parametrize("out", [LLMError("LLM HTTP 503"), [], {"title": "A1"}])
def test_model_failure_is_not_a_missing_fact(monkeypatch, out):
    add_fact(BRAND, "星澜 A1 售价 299 元", "price", "手册", **P)
    col("gap_reports").insert_one({"report_id": "g1", "question_id": "q1", **P})

    def llm(*a):
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(generator, "complete_json", llm)
    res = generator.generate_for_gap("g1", **P)
    assert res["status"] == "failed" and "再写一次" in res["reasons"][0]
    assert not col("pending_facts").count_documents({}) and not col("content_drafts").count_documents({"status": "approved"})
