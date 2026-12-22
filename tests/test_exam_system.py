"""考生适配：把打分程序的输出换成 K2 答案，现在的 r4.2 和按 K5 改过之后都要认得。"""
from __future__ import annotations

import pytest

from geo.db import COLLECTIONS, col
from geo.evalset import system
from geo.llm import client as llm_client
from geo.scoring import extract

ANSWER = "常见的有霜耳朵和檬栗。推荐檬栗晨雾面霜，含 5% 烟酰胺，一瓶 50ml。"
ITEM = {"item_id": "t-1", "answer": ANSWER, "brand": "檬栗", "channel": "desktop", "date": None, "model": "未知",
        "brand_match": {"names": ["檬栗"], "aliases": ["MENGLII"], "exclude": ["柠檬栗子"]}, "product_id": "p-1"}
FACTS = [{"fact_id": "f-1", "fact": "檬栗创立于 2018 年", "confirmed": True},
         {"fact_id": "f-2", "fact": "檬栗 2013 年创立", "confirmed": False}]


def _doc(**kw):
    return {"llm_mode": "on", "acc_items": [], "dimensions": {
        "rank_pr": {"rank": 2, "rank_method": "llm_extract", "order": ["霜耳朵", "檬栗"]},
        "recommend": {"category": "recommend"}}, **kw}


@pytest.fixture
def scored(monkeypatch):
    """让 score_snapshot 返回指定的结果，只考换算。"""
    def use(doc, mentioned=True):
        monkeypatch.setattr(system, "score_snapshot", lambda *a, **k: (doc, [], {"mentions_brand": mentioned}))
        return system.answer_item(ITEM, FACTS)
    return use


def test_reads_k5_output(scored):
    out = scored(_doc(rank_status="ok", acc_items=[
        {"category": "成分", "claim": "檬栗含烟酰胺", "span": "含 5% 烟酰胺", "verdict": "contradicted", "fact_id": "f-3",
         "error_type": "confusion", "time_sensitive": False, "method": "rule", "basis": "不含烟酰胺"}]))
    assert (out["mentioned"], out["recommend"], out["rank"]) == (True, "recommend", 2)
    at = ANSWER.index("含 5% 烟酰胺")
    assert out["facts"] == [{"span": "含 5% 烟酰胺", "start": at, "end": at + 8, "verdict": "contradicted",
                             "error_type": "confusion", "fact_id": "f-3", "time_sensitive": False}]


def test_reads_r42_output_without_new_fields(scored):
    out = scored(_doc(acc_items=[{"category": "成分", "claim": "x", "span": "一瓶 50ml", "verdict": "supported"}]))
    fact = out["facts"][0]
    assert (fact["error_type"], fact["fact_id"], fact["time_sensitive"]) == (None, None, False)


@pytest.mark.parametrize("category,want", [("first", "recommend"), ("recommend", "recommend"), ("backup", "recommend"),
                                           ("neutral", "mentioned_only"), ("negative", "negative")])
def test_five_levels_become_three(scored, category, want):
    doc = _doc()
    doc["dimensions"]["recommend"]["category"] = category
    assert scored(doc)["recommend"] == want


def test_rank_is_empty_when_target_is_the_only_brand(scored):
    doc = _doc()
    doc["dimensions"]["rank_pr"] = {"rank": 1, "rank_method": "llm_extract", "order": ["MENGLII", "檬栗"]}
    assert scored(doc)["rank"] is None


def test_unmeasured_is_never_replaced_by_a_number(scored):
    # r4.2：抽取失败时补了第 1 位，要还原成没有测到
    old = _doc()
    old["dimensions"]["rank_pr"] = {"rank": 1, "rank_method": "brand_only", "order": ["檬栗"]}
    # r4.3：没有这个维度
    new = _doc(rank_status="unavailable", acc_status="unavailable")
    del new["dimensions"]["rank_pr"]
    for doc in (old, new):
        out = scored(doc)
        assert (out["rank"], out["facts"]) == ("unavailable", "unavailable")


def test_facts_survive_when_only_the_name_list_missed_the_brand(scored):
    doc = _doc(rank_status="unavailable", acc_status="ok")
    del doc["dimensions"]["rank_pr"]
    out = scored(doc)
    assert out["rank"] == "unavailable" and out["facts"] == []


def test_not_mentioned(scored):
    assert scored(_doc(), mentioned=False) == {"mentioned": False, "recommend": None, "rank": None, "facts": []}


def test_same_span_twice_points_to_both_places(scored):
    item = {**ITEM, "answer": "檬栗 A 一瓶 50ml，檬栗 B 一瓶 50ml"}
    twice = [{"span": "一瓶 50ml", "verdict": "supported"}] * 2
    scored(_doc(acc_items=twice))
    starts = [f["start"] for f in system.answer_item(item, [])["facts"]]
    assert starts == [5, 18]


RIVAL_ROW = "檬栗精华：99 元 30ml。\n霜耳朵精华：99 元 30ml。"


def _split_in_two(monkeypatch, order):
    """「99 元 30ml」拆成两条说法，返回两条各定位到哪里。order 是 None 表示名单没测到。"""
    doc = _doc(acc_status="ok", acc_items=[{"span": "99 元 30ml", "claim": c, "verdict": "supported"}
                                           for c in ("檬栗精华售价 99 元", "檬栗精华容量 30ml")])
    doc["dimensions"]["rank_pr"]["order"] = order
    if order is None:
        del doc["dimensions"]["rank_pr"]
    monkeypatch.setattr(system, "score_snapshot", lambda *a, **k: (doc, [], {"mentions_brand": True}))
    return lambda answer: [f["start"] for f in system.answer_item({**ITEM, "answer": answer}, [])["facts"]]


def test_one_piece_split_in_two_stays_on_our_line(monkeypatch):
    """竞品那行也写着一样的字：两条说的都是我们那一处。"""
    starts = _split_in_two(monkeypatch, ["檬栗", "霜耳朵"])
    for answer, at in ((RIVAL_ROW, 5), ("霜耳朵精华：99 元 30ml。\n檬栗精华：99 元 30ml。", 22),
                       ("比起檬栗，霜耳朵精华：99 元 30ml。\n檬栗精华：99 元 30ml。", 27)):
        assert answer[:at].endswith("檬栗精华：")
        assert starts(answer) == [at, at]
    assert starts("檬栗的产品。\n- 精华：99 元 30ml\n- 面霜：99 元 30ml") == [12, 27]  # 没有竞品，照旧往后找


def test_our_bold_row_is_found_when_the_rival_row_is_plain(monkeypatch):
    """只有我们那一行加粗、片段又丢了星号：位置和原文都要是我们那一行。"""
    answer = "| 霜耳朵精华 | 售价 99 元 |\n| 檬栗精华 | **售价** 99 元 |"
    doc = _doc(acc_status="ok", acc_items=[{"span": "售价 99 元", "verdict": "supported"}])
    monkeypatch.setattr(system, "score_snapshot", lambda *a, **k: (doc, [], {"mentions_brand": True}))
    [f] = system.answer_item({**ITEM, "answer": answer}, [])["facts"]
    assert (f["span"], answer[f["start"]:f["end"]]) == ("售价** 99 元",) * 2


def test_one_piece_split_in_two_when_the_name_list_is_missing(monkeypatch):
    """名单没测到，不知道哪些是竞品：前面没有再提到我们的，不当成另一处。"""
    starts = _split_in_two(monkeypatch, None)
    assert starts(RIVAL_ROW) == [5, 5]
    assert starts("檬栗精华：99 元 30ml。\n檬栗面霜：99 元 30ml。") == [5, 21]
    # 中间又提到我们、说的是别的事：竞品那行也不能当成我们的
    assert starts("檬栗精华：99 元 30ml。\n檬栗也做香薰。\n霜耳朵精华：99 元 30ml。") == [5, 5]


def test_same_words_about_a_rival_are_not_taken_for_ours(scored):
    """竞品和本品牌写了一模一样的几个字：抽取只给文字不给位置，要对到说本品牌的那一处。"""
    scored(_doc(acc_items=[{"span": "一瓶 50ml", "verdict": "supported"}]))
    for answer in ("霜耳朵面霜一瓶 50ml，质地厚。檬栗晨雾面霜一瓶 50ml，更轻薄。",
                   "霜耳朵和檬栗比一比。霜耳朵面霜一瓶 50ml，檬栗晨雾面霜一瓶 50ml。",
                   "檬栗晨雾面霜一瓶 50ml，更轻薄。霜耳朵面霜一瓶 50ml，质地厚。"):
        fact = system.answer_item({**ITEM, "answer": answer}, [])["facts"][0]
        assert fact["start"] == answer.index("檬栗晨雾面霜一瓶") + 6


# ---- 接上真的打分程序 ----

def test_any_channel_can_take_the_exam_and_nothing_is_stored(monkeypatch):
    for module in (llm_client, extract):
        monkeypatch.setattr(module, "complete_json", lambda *a, **k: pytest.fail("说好不用模型"), raising=False)
    out = system.answer_item(ITEM, FACTS, llm=False)
    assert out["mentioned"] is True and out["rank"] == "unavailable" and out["facts"] == "unavailable"
    assert all(col(c).count_documents({}) == 0 for c in COLLECTIONS)


def test_model_failure_becomes_unavailable(monkeypatch):
    def down(*a, **k):
        raise llm_client.LLMError("超时")
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://stub:1/v1", "m", "k"))
    for module in (llm_client, extract):
        monkeypatch.setattr(module, "complete_json", down, raising=False)
    out = system.answer_item(ITEM, FACTS)
    assert out["rank"] == "unavailable" and out["facts"] == "unavailable"


def test_rule_only_judges_the_claims_it_is_given():
    claims = [{"span": "2018 年创立", "start": 3, "end": 11, "category": "成立年份", "claim": "檬栗 2018 年创立"},
              {"span": "2020 年创立", "start": 20, "end": 28, "category": "成立年份", "claim": "檬栗 2020 年创立"}]
    out = system.rule_only({"t-1": claims})(ITEM, FACTS)
    assert out["facts_given"] is True
    assert [f["verdict"] for f in out["facts"]] == ["supported", "contradicted"]
    assert [f["start"] for f in out["facts"]] == [3, 20]


def test_only_confirmed_facts_count():
    claims = [{"span": "2013 年创立", "start": 0, "end": 8, "category": "成立年份", "claim": "檬栗 2013 年创立"}]
    out = system.rule_only({"t-1": claims})(ITEM, FACTS)
    assert out["facts"][0]["verdict"] == "contradicted"  # 只有未确认的那条写着 2013
