"""重复采样、按轮次出报表、围绕原问题生成内容。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.routers import runs as runs_router
from geo.analysis.compare import compare_rounds
from geo.collector import doubao
from geo.content import generator as content
from geo.content.prompt_v1 import build_user
from geo.db import col
from geo.diagnosis.engine import diagnose
from geo.pipeline.run import _score_step
from geo.report import generator as report

PID = "p-repeat"
BRAND = "小奥汀"


def _question(qid, text="平价眼线笔有哪些推荐", brand=False, version="formal"):
    col("questions").insert_one({"question_id": qid, "text": text, "question_set_version": version,
                                 "frozen": True, "contains_brand_word": brand, "product_id": PID})


def _save(qid, answer, rnd=1, cited=(), version="formal"):
    return doubao._build_and_save({"question_id": qid, "question_set_version": version, "product_id": PID},
                                  answer, list(cited), rnd)


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("geo.config.get_settings",
                        lambda: SimpleNamespace(llm_base_url="", report_language="zh"))
    col("products").insert_one({"product_id": PID, "name": BRAND})


# ---- 1. 重复采样 ----
def test_repeats_append_instead_of_overwrite():
    _question("q1")
    for i in range(5):
        _save("q1", f"第{i}次回答")
    docs = list(col("eval_snapshots").find({"question_id": "q1"}))
    assert [d["repeat_idx"] for d in docs] == [1, 2, 3, 4, 5]
    assert len({d["raw_answer_full"] for d in docs}) == 5


def test_legacy_snapshot_counts_as_first_repeat():
    _question("q1")
    col("eval_snapshots").insert_one({"question_id": "q1", "question_set_version": "formal",
                                      "platform": "doubao", "product_id": PID, "raw_answer_full": "旧回答"})
    assert _save("q1", "新回答")["repeat_idx"] == 2


@pytest.fixture()
def browser(monkeypatch):
    """替掉浏览器：asked 记录提问顺序，fail 决定哪些问句采不到。"""
    st = SimpleNamespace(asked=[], fail=lambda text: False)

    @contextmanager
    def fake_playwright():
        yield None

    monkeypatch.setattr("playwright.sync_api.sync_playwright", fake_playwright)
    page = SimpleNamespace(goto=lambda *a, **k: None, screenshot=lambda **k: None)
    monkeypatch.setattr(doubao, "_open_page", lambda p, h: (SimpleNamespace(close=lambda: None), page))
    monkeypatch.setattr(doubao, "ensure_login_web", lambda *a, **k: True)
    monkeypatch.setattr(doubao, "_reset_conversation", lambda p: None)
    monkeypatch.setattr(doubao, "_human_pause", lambda *a: None)
    monkeypatch.setattr(doubao, "_send_question", lambda p, text: st.asked.append(text))
    monkeypatch.setattr(doubao, "_extract_cited", lambda p: [])

    def answer(_page):
        if st.fail(st.asked[-1]):
            raise doubao.CollectError("captcha_unresolved_skipped")
        return f"{BRAND}可以看看"

    monkeypatch.setattr(doubao, "_extract_answer", answer)
    return st


def test_batch_asks_each_question_n_times_in_a_new_round(browser):
    _question("q1", "甲")
    _question("q2", "乙")
    res = doubao.collect_batch("formal", product_id=PID, repeats=5, no_tty=True)
    assert len(res) == 10 and all(r["ok"] for r in res)
    assert browser.asked == ["甲", "乙"] * 5  # 同一题隔开问，不连着问
    assert col("eval_snapshots").count_documents({"question_id": "q1", "collect_round": 1}) == 5
    doubao.collect_batch("formal", product_id=PID, repeats=1, no_tty=True)
    assert col("eval_snapshots").count_documents({"collect_round": 1}) == 10  # 上一轮原样保留
    assert col("eval_snapshots").count_documents({"collect_round": 2}) == 2


def test_single_question_goes_into_latest_round(browser):
    _question("q1", "甲")
    _save("q1", "旧回答", rnd=3)
    doubao.collect_batch("formal", product_id=PID, repeats=1, no_tty=True, only_question_id="q1")
    assert [s["repeat_idx"] for s in col("eval_snapshots").find({"collect_round": 3})] == [1, 2]


def test_batch_stops_after_consecutive_failures(browser):
    for i in range(4):
        _question(f"q{i}", f"问{i}")
    browser.fail = lambda text: True
    res = doubao.collect_batch("formal", product_id=PID, repeats=5, no_tty=True)
    assert len(browser.asked) == doubao.MAX_CONSECUTIVE_FAILS
    assert len(res) == 20 and not any(r["ok"] for r in res)  # 没问的也计入失败
    assert col("eval_snapshots").count_documents({}) == 0


def test_active_run_window_grows_with_repeats():
    col("eval_runs").insert_one({"product_id": PID, "status": "running", "repeats": 5,
                                 "started_at": datetime.now(timezone.utc) - timedelta(hours=10)})
    assert runs_router._active_run(PID)
    col("eval_runs").update_one({}, {"$set": {"repeats": 1}})
    assert runs_router._active_run(PID) is None


# ---- 2. 诊断、对比、报表 ----
def test_diagnose_merges_repeats_of_one_question():
    _question("q1")
    _question("q2")
    for a in (f"{BRAND}不错", "没有提到", "没有提到"):
        _save("q1", a)
    for _ in range(3):
        _save("q2", "没有提到")
    gaps = [g for g in diagnose("formal", "doubao", entity=BRAND, product_id=PID)["gaps_detail"]
            if g["gap_type"] == "visibility"]
    assert {(g["question_id"], g["severity"]) for g in gaps} == {("q1", "med"), ("q2", "high")}
    assert "3 次回答中 2 次" in next(g for g in gaps if g["question_id"] == "q1")["evidence"]


def test_compare_only_uses_common_questions():
    _question("q1")
    _question("q2")
    _save("q1", f"{BRAND}不错", 1)
    _save("q2", f"{BRAND}不错", 1)
    _save("q1", "没有提到", 2)
    c = compare_rounds("formal", "doubao", 2, 1, product_id=PID)
    assert (c["common_questions"], c["base"]["n"], c["cur"]["n"], c["delta_mention"]) == (1, 1, 1, -1.0)


def test_wilson_known_values():
    lo, hi = report.wilson(3, 250)
    assert (round(lo, 3), round(hi, 3)) == (0.004, 0.035)  # 与指标规范里的复算值一致
    assert report.wilson(0, 0) is None
    assert report.wilson(0, 50)[0] == 0.0 and round(report.wilson(0, 50)[1], 3) == 0.071
    assert report.wilson(5, 5)[1] == 1.0


def test_report_shows_rates_with_intervals_and_sites():
    _question("q1")
    _question("q2", "眼影盘怎么选")
    _question("b1", "小奥汀怎么样", brand=True)
    zhihu = ["https://www.zhihu.com/question/1", "https://zhihu.com/p/2", "https://www.doubao.com/chat/3"]
    _save("q1", f"{BRAND}不错", cited=zhihu)
    _save("q1", "没有提到", cited=["https://www.zhihu.com/a", "https://b.example.com/x", "not a url"])
    _save("q2", "没有提到")
    _save("q2", "没有提到")
    _save("b1", f"{BRAND}是彩妆品牌")
    _score_step("formal", "doubao", PID)
    rows = report.collect_run_data("formal", "doubao", product_id=PID)
    html = report.render_html(rows, "zh", BRAND, False, report.question_counts("formal", PID, rows), 1)
    assert "1/4 = 25.0%（4.6%–69.9%）" in html      # 按回答数
    assert "1/2 = 50.0%（9.5%–90.5%）" in html      # 按问句数
    assert "<td>2</td><td>1</td></tr>" in html       # 每题 2 次，1 题前后不一致
    assert "<tr><td>zhihu.com</td><td>2/4</td><td>0/1</td></tr>" in html
    assert "doubao.com" not in html
    assert "带引用链接的回答：2/5" in html


def test_report_uses_latest_round_only():
    _question("q1")
    _save("q1", f"{BRAND}不错", 1)
    _save("q1", "没有提到", 2)
    assert [r["snapshot"]["collect_round"] for r in
            report.collect_run_data("formal", "doubao", product_id=PID)] == [2]
    assert [r["snapshot"]["collect_round"] for r in
            report.collect_run_data("formal", "doubao", product_id=PID, collect_round=1)] == [1]


# ---- 3. 内容生成 ----
FACT = {"fact_id": "f1", "entity": BRAND, "fact": f"{BRAND}眼线笔售价 59 元", "source_url": "https://e.com/1",
        "product_id": PID, "confirmed": True}


def _gap(qid="q1"):
    col("gap_reports").insert_one({"report_id": "g1", "question_id": qid, "gap_type": "visibility",
                                   "evidence": "snapshot abc: 未提及品牌", "question_set_version": "formal",
                                   "product_id": PID})


def test_content_uses_question_and_brand(monkeypatch):
    _question("q1", "平价眼线笔有哪些推荐")
    _gap()
    col("brand_facts").insert_one(dict(FACT))
    seen = {}
    real = content.retrieve
    monkeypatch.setattr(content, "retrieve", lambda q, **k: seen.update(query=q) or real(q, **k))

    def llm(system, user):
        seen["prompt"] = user
        return {"answerable": True, "title": f"{BRAND}眼线笔", "summary": f"{BRAND}眼线笔售价 59 元",
                "body_paragraphs": [f"{BRAND}眼线笔售价 59 元。"], "used_fact_ids": ["f1"],
                "source_urls": ["https://e.com/1"]}

    monkeypatch.setattr(content, "complete_json", llm)
    assert content.generate_for_gap("g1", product_id=PID)["status"] == "pending_review"
    assert seen["query"] == "平价眼线笔有哪些推荐"
    assert "用户原问题: 平价眼线笔有哪些推荐" in seen["prompt"] and f"品牌: {BRAND}" in seen["prompt"]
    assert "华为" not in seen["prompt"]
    d = col("content_drafts").find_one({})
    assert (d["entity"], d["question_text"], d["prompt_version"]) == (BRAND, "平价眼线笔有哪些推荐", "content_v2")


def test_content_not_written_when_facts_cannot_answer(monkeypatch):
    _question("q1", "平价眼线笔有哪些推荐")
    _gap()
    col("brand_facts").insert_one(dict(FACT))
    calls = []
    monkeypatch.setattr(content, "complete_json",
                        lambda s, u: calls.append(1) or {"answerable": False, "missing": "防水时长"})
    r = content.generate_for_gap("g1", product_id=PID)
    assert r["status"] == "pending_fact" and "防水时长" in r["reasons"][0]
    assert len(calls) == 1
    assert "防水时长" in col("pending_facts").find_one({})["missing_desc"]


def test_content_without_question_or_product(monkeypatch):
    monkeypatch.setattr(content, "complete_json", lambda *a: pytest.fail("不应调用 LLM"))
    _gap("q-missing")
    col("brand_facts").insert_one(dict(FACT))
    assert content.generate_for_gap("g1", product_id=PID)["reasons"] == ["no question"]
    col("gap_reports").delete_many({})
    _question("q1")
    _gap()
    assert content.generate_for_gap("g1", product_id="p-none")["reasons"] == ["no brand"]


def test_prompt_has_no_default_brand():
    assert "华为" not in build_user({}, [], "问题", BRAND)
