"""报表数字口径：未提及不给推荐分、没采到不算成功、已删问句不统计、品牌词问句单列。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from geo.analysis.compare import compare_rounds
from geo.collector import assist, doubao
from geo.db import col
from geo.diagnosis.engine import diagnose
from geo.llm import client as llm_client
from geo.pipeline.run import _score_step
from geo.report import generator
from geo.scoring import r4

PID = "p-metrics"
NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


# ---- 1. 未提及品牌 ----
def test_not_mentioned_scores_zero_without_llm(monkeypatch):
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://127.0.0.1/v1", "m", ""))

    def boom(*a, **k):
        raise AssertionError("未提及品牌时不应调用 LLM")

    monkeypatch.setattr(llm_client, "complete_json", boom)
    snap = {"_id": "s1", "collect_path": "c_web", "scoring_eligible": True, "platform": "doubao",
            "model_or_product_version": "未验证", "question_id": "q1", "product_id": PID,
            "collected_at": NOW, "collect_method": "playwright_c_web", "cited_urls": [],
            "raw_answer_full": "首选某某家，强烈推荐。"}
    doc, _, writeback = r4.score_snapshot(snap, "星澜", llm_enabled=True)
    assert doc["dimensions"]["recommend"]["score"] == 0.0
    assert doc["dimensions"]["recommend"]["category"] == "not_mentioned"
    assert doc["total_score"] == 0.0
    assert writeback["recommend"] == "not_mentioned"


# ---- 2. 没采到回答 ----
class FakePage:
    """answers：每次读取依次返回，读完停在最后一个；captcha：验证码是否可见（可调用）。"""

    def __init__(self, answers, captcha=lambda: False):
        self.answers, self.captcha = list(answers), captcha
        self.frames = [SimpleNamespace(locator=lambda _sel: SimpleNamespace(
            count=lambda: int(self.captcha()), first=SimpleNamespace(is_visible=self.captcha)))]

    def query_selector_all(self, _sel):
        cur = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return [SimpleNamespace(inner_text=lambda: cur)] if cur else []


@pytest.fixture()
def clock(monkeypatch):
    t = SimpleNamespace(now=0.0)
    monkeypatch.setattr(doubao, "time", SimpleNamespace(
        time=lambda: t.now, monotonic=lambda: t.now, sleep=lambda s: setattr(t, "now", t.now + s)))
    monkeypatch.setattr(assist, "pump", lambda page: None)
    return t


def test_extract_answer_ok(clock):
    text = "这是一段已经输出完成的回答，长度超过二十个字，可以返回。"
    assert doubao._extract_answer(FakePage(["", "这是", text]), {}) == text


def test_extract_short_stable_answer_ok(clock):
    assert doubao._extract_answer(FakePage(["适合。"]), {}) == "适合。"


def test_extract_no_answer_fails(clock):
    with pytest.raises(doubao.CollectError, match="no_answer_timeout"):
        doubao._extract_answer(FakePage([""]), {})


def test_extract_still_streaming_fails(clock):
    with pytest.raises(doubao.CollectError, match="answer_incomplete_timeout"):
        doubao._extract_answer(FakePage(["字" * i for i in range(1, 500)]), {})


def test_late_captcha_fails(clock):
    """验证码在发送几秒后才弹出，且一直没人处理。"""
    usage = {"captcha": 0}
    with pytest.raises(doubao.CollectError, match="captcha_unresolved"):
        doubao._extract_answer(FakePage([""], captcha=lambda: clock.now >= 6), usage)
    assert usage == {"captcha": 1}


def test_captcha_solved_then_answer(clock):
    text = "人工过了验证码之后，正常拿到的一段完整回答内容。"
    page = FakePage([text], captcha=lambda: clock.now < 30)
    usage = {"captcha": 0}
    assert doubao._extract_answer(page, usage) == text and usage == {"captcha": 1}


def test_every_captcha_counts_even_without_an_answer(clock):
    """弹两次、都过掉了，最后还是没等到回答。"""
    page = FakePage([""], captcha=lambda: 6 <= clock.now < 10 or 20 <= clock.now < 30)
    usage = {"captcha": 0}
    with pytest.raises(doubao.CollectError, match="no_answer_timeout"):
        doubao._extract_answer(page, usage)
    assert usage == {"captcha": 2}


@pytest.mark.parametrize("broken", ["_last_answer", "_extract_cited"])
def test_captcha_counts_even_if_the_page_breaks_afterwards(clock, monkeypatch, broken):
    """验证码过掉之后，等回答或者抓来源时页面出错，那一次也要数进去。"""
    def boom(_page):
        raise RuntimeError("页面刷新了")
    monkeypatch.setattr(doubao, "_reset_conversation", lambda p: None)
    monkeypatch.setattr(doubao, "_send_question", lambda p, text: None)
    monkeypatch.setattr(doubao, broken, boom)
    page = FakePage(["人工过了验证码之后，正常拿到的一段完整回答内容。"], captcha=lambda: clock.now < 10)
    with pytest.raises(RuntimeError, match="页面刷新了") as e:
        doubao._ask(page, {"question_id": "q1", "text": "哪款面霜好", "collect_round": 1})
    assert e.value.usage == {"captcha": 1}


def test_empty_answer_never_saved():
    with pytest.raises(doubao.CollectError):
        doubao._build_and_save({"question_id": "q1", "question_set_version": "formal"}, "  \n", [], 1)
    assert col("eval_snapshots").count_documents({}) == 0


# ---- 3/4. 已删问句、品牌词问句 ----
def _add(qid, answer, brand=False, deleted=False, rnd=1):
    if not col("questions").find_one({"question_id": qid}):
        col("questions").insert_one({
            "question_id": qid, "text": f"问句{qid}", "question_set_version": "formal", "frozen": True,
            "contains_brand_word": brand, "product_id": PID, **({"deleted_at": NOW} if deleted else {})})
    col("eval_snapshots").insert_one({
        "question_id": qid, "question_set_version": "formal", "platform": "doubao", "collect_round": rnd,
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": False, "product_id": PID,
        "model_or_product_version": "未验证", "collect_method": "playwright_c_web", "cited_urls": [],
        "raw_answer_full": answer, "mentions_brand": "星澜" in answer,
        "collected_at": datetime.now(timezone.utc) - timedelta(minutes=1)})


@pytest.fixture()
def data(monkeypatch):
    monkeypatch.setattr("geo.config.get_settings",
                        lambda: SimpleNamespace(llm_base_url="", report_language="zh"))
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    _add("n1", "可以看看星澜。")
    _add("n2", "平价彩妆很多。")
    _add("n3", "")                                # 没采到
    _add("b1", "星澜是彩妆品牌。", brand=True)
    _add("d1", "星澜不错。", deleted=True)       # 问句已删


def test_score_diagnose_skip_empty_and_deleted(data):
    assert _score_step("formal", "doubao", PID) == {"scored": 3, "trace_invalid": 0, "path_rejected": 0}
    d = diagnose("formal", "doubao", entity="星澜", product_id=PID)
    assert d["snapshots"] == 3
    assert [g["question_id"] for g in d["gaps_detail"] if g["gap_type"] == "visibility"] == ["n2"]


def test_report_separates_brand_questions(data):
    _score_step("formal", "doubao", PID)
    rows = generator.collect_run_data("formal", "doubao", product_id=PID)
    assert {r["snapshot"]["question_id"] for r in rows} == {"n1", "n2", "b1"}
    counts = generator.question_counts("formal", PID, rows)
    assert counts == {"natural": 3, "branded": 1, "scenario": 0, "structured": 0}
    html = generator.render_html(rows, "zh", "星澜", False, counts)
    assert "<tr><td>不含品牌名（主指标）</td><td>3</td><td>2</td>" in html
    assert "问句n1" in html and "问句d1" not in html
    natural = [r for r in rows if r["snapshot"]["question_id"] != "b1"]
    assert generator._stats(natural)["mr"] == 0.5


def test_report_without_data_renders():
    counts = generator.question_counts("formal", PID, [])
    html = generator.render_html([], "en", "X", False, counts)
    assert "no data" in html and "None" not in html


def test_compare_uses_non_brand_questions(data):
    _add("n1", "没有提到。", rnd=2)
    _add("n2", "没有提到。", rnd=2)
    _add("b1", "星澜还行。", brand=True, rnd=2)
    c = compare_rounds("formal", "doubao", 2, 1, product_id=PID)
    assert (c["base"]["n"], c["base"]["mention_rate"], c["cur"]["mention_rate"]) == (2, 0.5, 0.0)
    assert c["delta_mention"] == -0.5
    assert c["cur"]["branded"]["mention_rate"] == 1.0


def test_strategy_denominators():
    from geo.report.metrics import measure
    rows = [{"question": {"strategy": mode, "contains_brand_word": branded},
             "snapshot": {"question_id": str(i)},
             "score": {"dimensions": {"mention": {"score": hit}}, "total_score": 0}}
            for i, (mode, branded, hit) in enumerate([
                ("natural", False, 0), ("natural", True, 1), ("structured", False, 1), ("scenario", False, 1)])]
    m = measure(rows)
    assert (m["mention"]["k"], m["mention"]["n"]) == (0, 1)
    assert m["by_strategy"]["structured"]["k"] == m["by_strategy"]["scenario"]["k"] == 1
