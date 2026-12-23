"""r4 打分引擎单元测试（mock LLM，不依赖 Mongo / 端点）。

对账锚点：2026-12-21 实样 total=0.5365（mention 1.0 / rank21 PR=0.2242 / neutral 0.2 / ACC 跳过）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402

from geo.llm import client as llm_client  # noqa: E402
from geo.scoring import extract as extract_mod  # noqa: E402
from geo.scoring import r4  # noqa: E402
from geo.scoring.r1 import TraceabilityError  # noqa: E402

ANSWER_21 = "盘点彩妆品牌：" + "、".join(f"{i}号品牌X{i}" for i in range(1, 21)) + \
    "。星澜：眼线、彩妆色彩风格鲜明。"

BASE = {
    "_id": "mem-r4-0001",
    "collect_path": "c_web", "scoring_eligible": True, "platform": "doubao",
    "model_or_product_version": "未验证", "question_id": "q-0001",
    "product_id": "p-test", "collected_at": "2026-12-21T00:00:00Z",
    "collect_method": "playwright_c_web", "cited_urls": [],
}


def _snap(answer: str) -> dict:
    s = dict(BASE)
    s["raw_answer_full"] = answer
    return s


@pytest.fixture(autouse=True)
def _stub_model(monkeypatch):
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://127.0.0.1:1/v1", "m", "k"))


def _mock_llm(monkeypatch, brands=None, facts=None, rubric=None, fail_extract=False, fail_rubric=False):
    def fake_extract(answer, brand_word, **kw):
        if fail_extract:
            raise llm_client.LLMError("mock fail")
        b = brands if brands is not None else ([brand_word] if brand_word in answer else [])
        return {"brands": b, "facts": facts or []}

    def fake_complete_json(system, user, **kw):
        if rubric is None or fail_rubric:
            raise llm_client.LLMError("mock rubric fail")
        return rubric

    monkeypatch.setattr(extract_mod, "extract_from_answer", fake_extract)
    monkeypatch.setattr(llm_client, "complete_json", fake_complete_json)


def test_db_replay_anchor_05365(monkeypatch):
    """对账锚点：DB 实样（rank21, neutral, 1 条 unverified 事实点→ACC 跳过）。"""
    _mock_llm(monkeypatch, brands=[f"{i}号品牌X{i}" for i in range(1, 21)] + ["星澜"],
              facts=[{"category": "主营产品线", "claim": "眼线、彩妆色彩风格鲜明。",
                      "span": "星澜：眼线、彩妆色彩风格鲜明。"}],
              rubric={"category": "neutral", "basis": "星澜：眼线、彩妆色彩风格鲜明"})
    doc, pending, writeback = r4.score_snapshot(_snap(ANSWER_21), "星澜", fact_entries=[], llm_enabled=True)
    assert doc["dimensions"]["rank_pr"]["rank"] == 21
    assert doc["dimensions"]["rank_pr"]["score"] == 0.2242
    assert doc["dimensions"]["rank_pr"]["order"][-1] == "星澜"
    assert doc["dimensions"]["recommend"]["category"] == "neutral"
    assert "acc" not in doc["dimensions"]
    assert doc["total_score"] == pytest.approx(0.5365, abs=1e-4)
    assert doc["acc_items"][0]["verdict"] == "unverified"
    assert len(pending) == 1 and pending[0]["source"] == "acc"
    assert writeback["brand_rank"] == 21 and writeback["recommend"] == "neutral"


def test_llm_off_degrades(monkeypatch):
    """LLM 关闭：llm_mode=off、位次没测到、词表兜底分档、ACC 跳过。"""
    doc, pending, writeback = r4.score_snapshot(_snap("推荐 A 品牌，星澜也不错，值得推荐。"), "星澜", llm_enabled=False)
    assert doc["llm_mode"] == "off"
    assert "rank_pr" not in doc["dimensions"] and doc["rank_status"] == "unavailable"
    assert doc["dimensions"]["recommend"]["method"] == "lexicon_offline"
    assert doc["dimensions"]["recommend"]["score"] == 0.7  # 词表「值得推荐」
    assert "acc" not in doc["dimensions"]
    w = sum(d["weight"] for d in doc["dimensions"].values())
    assert w == pytest.approx(0.60)


def test_extract_failure_keeps_other_dimensions(monkeypatch):
    """名单没抽到只影响位次，推荐分档照常。"""
    _mock_llm(monkeypatch, fail_extract=True, rubric={"category": "first", "basis": "星澜"})
    doc, _, _ = r4.score_snapshot(_snap("首选星澜。"), "星澜", llm_enabled=True)
    assert "rank_pr" not in doc["dimensions"]
    assert doc["dimensions"]["recommend"]["method"] == "llm_rubric"
    assert doc["dimensions"]["recommend"]["score"] == 1.0


def test_acc_exclusive_contradicted(monkeypatch):
    """排他型类目：知识库有同类条目但数值不匹配 → contradicted + acc_risk + ACC 参与总分。"""
    _mock_llm(monkeypatch, brands=["甲"],
              facts=[{"category": "价格区间", "claim": "甲眼线液笔售价 299 元", "span": "售价 299 元"},
                     {"category": "价格区间", "claim": "甲眼线液笔售价 199 元", "span": "售价 199 元"}],
              rubric={"category": "neutral", "basis": "甲"})
    facts_kb = [{"fact_id": "f-1", "entity": "甲", "fact": "甲眼线液笔价格 199 元"}]
    doc, pending, _ = r4.score_snapshot(
        _snap("甲眼线液笔售价 199 元，另有售价 299 元版本。"), "甲",
        fact_entries=facts_kb, llm_enabled=True)
    verdicts = [f["verdict"] for f in doc["acc_items"]]
    assert verdicts == ["contradicted", "supported"]
    assert doc["dimensions"]["acc"]["score"] == 0.5
    assert doc["acc_risk"] == [{"category": "价格区间", "claim": "甲眼线液笔售价 299 元", "span": "售价 299 元"}]
    assert "acc" in doc["dimensions"]
    assert pending == []
    assert doc["acc_items"][0] == {
        "category": "价格区间", "claim": "甲眼线液笔售价 299 元", "span": "售价 299 元",
        "verdict": "contradicted", "fact_id": "f-1", "error_type": "factual", "time_sensitive": True,
        "method": "rule", "basis": "甲眼线液笔价格 199 元"}


def test_acc_without_product_name_is_not_compared(monkeypatch):
    """说法里没说是哪个产品的价格，就不能拿某个产品的价格判它错。"""
    _mock_llm(monkeypatch, brands=["甲"],
              facts=[{"category": "价格区间", "claim": "售价 299 元", "span": "售价 299 元"}],
              rubric={"category": "neutral", "basis": "甲"})
    doc, _, _ = r4.score_snapshot(_snap("甲新品售价 299 元。"), "甲",
                                  fact_entries=[{"fact": "甲眼线液笔价格 199 元"}], llm_enabled=True)
    assert doc["acc_items"][0]["verdict"] == "unverified"
    assert "acc" not in doc["dimensions"] and doc["acc_risk"] == []


def test_acc_wording_goes_to_the_model(monkeypatch):
    """文字类说法由模型对照资料；模型回的内容不能用时记查不到，不影响其他维度。"""
    fact = {"fact_id": "f-2", "entity": "甲", "fact": "甲眼线液笔笔尖纤细，适合新手描画"}
    claim = {"category": "功效宣称", "claim": "甲眼线液笔新手容易上手", "span": "新手容易上手"}

    def run(reply):
        _mock_llm(monkeypatch, brands=["甲"], facts=[claim], rubric={"category": "neutral", "basis": "甲"})
        rubric = llm_client.complete_json
        monkeypatch.setattr(llm_client, "complete_json",
                            lambda system, user, **kw: rubric(system, user) if system == r4._RUBRIC_SYSTEM else reply())
        return r4.score_snapshot(_snap("甲眼线液笔新手容易上手。"), "甲", fact_entries=[fact], llm_enabled=True)[0]

    doc = run(lambda: {"basis": "适合新手描画", "verdict": "supported", "error_type": None})
    assert (doc["acc_items"][0]["verdict"], doc["acc_items"][0]["method"]) == ("supported", "llm")
    assert doc["dimensions"]["acc"]["score"] == 1.0

    def broken():
        raise llm_client.LLMError("输出非 JSON")
    doc = run(broken)
    assert (doc["acc_items"][0]["verdict"], doc["acc_items"][0]["method"]) == ("unverified", "none")
    assert "acc" not in doc["dimensions"] and doc["dimensions"]["recommend"]["method"] == "llm_rubric"


def test_invented_number_falls_back_to_original_text(monkeypatch):
    """模型改写时多出来的数字不能当成回答说过的话。"""
    answer = "甲眼线液笔售价 199 元。"
    monkeypatch.setattr(llm_client, "complete_json", lambda s, u, **kw: {"brands": ["甲"], "facts": [
        {"category": "价格区间", "claim": "甲眼线液笔售价 299 元", "span": "甲眼线液笔售价 199 元"}]})
    out = extract_mod.extract_from_answer(answer, "甲")
    assert out["facts"][0]["claim"] == "甲眼线液笔售价 199 元"


@pytest.mark.parametrize("answer,claim", [
    ("檬栗在上海有三十家专柜。", "檬栗在上海有 30 家专柜"), ("檬栗在上海有 3 千家专柜。", "檬栗在上海有 3000 家专柜"),
    ("檬栗在上海有 30 家专柜。", "檬栗在上海有三十家专柜"), ("檬栗在上海有两百零五家专柜。", "檬栗在上海有 205 家专柜"),
    ("檬栗的门店有 1.5 万家。", "檬栗的门店有 15000 家"), ("檬栗一共 5 到 10 万家门店。", "檬栗一共 5 万到 10 万家门店")])
def test_same_number_written_differently_is_not_invented(answer, claim):
    """三十和 30、3 千和 3000 是同一个数，不能当成模型编的、把主语丢掉。"""
    fact = {"category": "服务网点", "claim": claim, "span": answer[-3:-1]}
    assert extract_mod.valid_facts([fact], answer) == [fact]


@pytest.mark.parametrize("answer,claim", [
    ("檬栗在上海有三十家专柜。", "檬栗在上海有 35 家专柜"), ("檬栗在上海有 3 千家专柜。", "檬栗在上海有 30000 家专柜")])
def test_changed_number_is_still_invented(answer, claim):
    [fact] = extract_mod.valid_facts([{"category": "服务网点", "claim": claim, "span": "家专柜"}], answer)
    assert fact["claim"] == "家专柜"


@pytest.mark.parametrize("answer,span,claim,fact", [
    ("檬栗在上海有三十家专柜。", "三十家专柜", "檬栗在上海有 35 家专柜", "檬栗全国有 120 家专柜"),
    ("檬栗的充电底座另外卖，两百元。", "两百元", "檬栗的充电底座售价 210 元", "檬栗售价 3999 元"),
    ("学生买檬栗只要一百九十九元。", "一百九十九元", "学生买檬栗只要 189 元", "檬栗售价 299 元"),
    ("檬栗精华售价 99 元。", "售价 99 元", "", "檬栗售价 299 元")])
def test_fragment_without_a_name_is_not_judged(monkeypatch, answer, span, claim, fact):
    """数字对不上（或没给说法）时只能退回原文片段。片段里没说是谁，就不能当成在说品牌去比；说法要留着，记查不到。"""
    monkeypatch.setattr(llm_client, "complete_json", lambda s, u, **kw: {"category": "neutral", "basis": "檬栗"} if s == r4._RUBRIC_SYSTEM
                        else {"brands": ["檬栗"], "facts": [{"category": "价格区间", "claim": claim, "span": span}]})
    doc, _, _ = r4.score_snapshot(_snap(answer), "檬栗", fact_entries=[{"fact_id": "f-1", "entity": "檬栗", "fact": fact}])
    [item] = doc["acc_items"]
    assert (item["claim"], item["span"], item["verdict"], item["method"]) == (span, span, "unverified", "none")
    assert "acc" not in doc["dimensions"] and doc["acc_risk"] == [] and doc["acc_status"] == "ok"
    assert set(item) == {"category", "claim", "span", "verdict", "fact_id", "error_type", "time_sensitive", "method", "basis"}


@pytest.mark.parametrize("span", ["檬栗精华售价 99 元", "晨雾面霜售价 99 元"])
def test_fragment_with_a_name_is_still_judged(monkeypatch, span):
    monkeypatch.setattr(llm_client, "complete_json", lambda s, u, **kw: {"category": "neutral", "basis": "檬栗"} if s == r4._RUBRIC_SYSTEM
                        else {"brands": ["檬栗"], "facts": [{"category": "价格区间", "claim": "檬栗售价 89 元", "span": span}]})
    facts = [{"fact_id": "f-1", "entity": "檬栗", "fact": "檬栗精华售价 299 元", "products": ["檬栗精华"]},
             {"fact_id": "f-2", "entity": "檬栗", "fact": "晨雾面霜售价 299 元", "products": ["晨雾面霜"]}]
    doc, _, _ = r4.score_snapshot(_snap(f"檬栗怎么样。{span}。"), "檬栗", fact_entries=facts)
    assert doc["acc_items"][0]["verdict"] == "contradicted"


def test_acc_exclusive_cross_brand_no_false_contradicted(monkeypatch):
    """排他类目不得拿他品牌条目判错：库只有云杉创立事实时，星澜成立断言→unverified（非 contradicted）。"""
    _mock_llm(monkeypatch, brands=["云杉", "星澜"],
              facts=[{"category": "成立年份", "claim": "星澜于2013年创立。", "span": "星澜于2013年创立。"}],
              rubric={"category": "neutral", "basis": "星澜"})
    doc, pending, _ = r4.score_snapshot(
        _snap("星澜于2013年创立。"), "星澜",
        fact_entries=[{"fact": "2017年，云杉创立，为冲破审美桎梏而来。"}], llm_enabled=True)
    assert doc["acc_items"][0]["verdict"] == "unverified"
    assert doc["acc_risk"] == [] and "acc" not in doc["dimensions"]
    assert len(pending) == 1


def test_acc_supported_brand_specific_ocr_spacing(monkeypatch):
    """品牌专属条目+OCR 隔空排版（「诞 生 于 2 0 1 3」）：归一后数值命中→supported，ACC 参与总分。"""
    _mock_llm(monkeypatch, brands=["星澜"],
              facts=[{"category": "成立年份", "claim": "星澜于2013年创立。", "span": "星澜于2013年创立。"}],
              rubric={"category": "neutral", "basis": "星澜"})
    doc, pending, _ = r4.score_snapshot(
        _snap("星澜于2013年创立。"), "星澜",
        fact_entries=[{"fact": "Little Xinglan星澜诞生于2013年，于2019 年 6 月 加 入 云海 集团。"}],
        llm_enabled=True)
    assert doc["acc_items"][0]["verdict"] == "supported"
    assert doc["dimensions"]["acc"]["score"] == 1.0
    assert pending == []


def test_sample_flag_deterministic():
    assert r4._sample_flag("6b292d830e2d5178f7e7e9ac") == r4._sample_flag("6b292d830e2d5178f7e7e9ac")


def test_guards():
    bad = _snap("星澜不错")
    bad.pop("raw_answer_full")
    with pytest.raises(TraceabilityError):
        r4.score_snapshot(bad, "星澜", llm_enabled=False)
    bad2 = _snap("星澜不错")
    bad2["collect_path"] = "rag_attribution"
    with pytest.raises(ValueError):
        r4.score_snapshot(bad2, "星澜", llm_enabled=False)
