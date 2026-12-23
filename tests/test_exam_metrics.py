"""考试计分：五个考点怎么算、说法怎么配对、区间怎么来。全部是手算得出的小例子。"""
from __future__ import annotations

import pytest

from geo.evalset.metrics import UNAVAILABLE, pair_spans, score_exam


def _fact(start, end, verdict="unverified", **kw):
    return {"span": "x" * (end - start), "start": start, "end": end, "verdict": verdict,
            "error_type": None, "fact_id": None, "time_sensitive": False, **kw}


def _k2(mentioned=True, recommend="mentioned_only", rank=None, facts=()):
    if not mentioned:
        return {"mentioned": False, "recommend": None, "rank": None, "facts": []}
    return {"mentioned": True, "recommend": recommend, "rank": rank, "facts": list(facts)}


def _exam(rows):
    """rows: [(分组, 标准答案, 系统答案)]"""
    items = [{"item_id": f"i{n}", "group": g} for n, (g, _, _) in enumerate(rows)]
    return score_exam(items, {f"i{n}": r[1] for n, r in enumerate(rows)},
                      {f"i{n}": r[2] for n, r in enumerate(rows)})


def test_mention_counts_false_alarms_and_misses():
    r = _exam([("a", _k2(), _k2()), ("b", _k2(), _k2(False)), ("c", _k2(False), _k2()), ("d", _k2(False), _k2(False))])
    m = r["points"]["mention"]
    assert (m["value"], m["k"], m["n"]) == (0.5, 2, 4)
    assert (m["false_positive"], m["false_negative"]) == (1, 1)
    assert m["items"] == {"right": 2, "wrong": 2, "unavailable": 0}


def test_recommend_only_scored_when_gold_mentions_brand():
    r = _exam([("a", _k2(recommend="recommend"), _k2(recommend="recommend")),
               ("b", _k2(recommend="negative"), _k2(recommend="recommend")),
               ("c", _k2(recommend="recommend"), _k2(recommend="mentioned_only")),
               ("d", _k2(False), _k2(recommend="recommend"))])
    m = r["points"]["recommend"]
    assert (m["k"], m["n"]) == (1, 3)                                  # 没提到的那条不进准确率
    assert (m["precision"]["k"], m["precision"]["n"]) == (1, 3)        # 但误报的「推荐」要拉低精确率
    assert (m["recall"]["k"], m["recall"]["n"]) == (1, 2)
    assert r["status"]["i3"]["recommend"] is None


def test_rank_must_match_exactly_and_unavailable_counts_as_wrong():
    r = _exam([("a", _k2(rank=2), _k2(rank=2)), ("b", _k2(rank=2), _k2(rank=1)),
               ("c", _k2(rank=None), _k2(rank=None)), ("d", _k2(rank=1), _k2(rank=UNAVAILABLE))])
    m = r["points"]["rank"]
    assert (m["k"], m["n"]) == (2, 4)
    assert m["items"] == {"right": 2, "wrong": 1, "unavailable": 1}
    assert r["status"]["i3"]["rank"] == "unavailable"


def test_answer_without_claims_yet_is_not_scored_on_facts():
    """人只标了前三项：说法没有标准答案，系统找出了几条都不算对也不算错。"""
    r = _exam([("a", {**_k2(rank=1), "facts": None}, _k2(rank=1, facts=[_fact(0, 4, "contradicted")]))])
    assert r["points"]["rank"]["k"] == 1
    for p in ("fact_extract", "fact_verdict"):
        assert r["points"][p]["n"] == 0 and r["points"][p]["items"] == {"right": 0, "wrong": 0, "unavailable": 0}
    assert r["points"]["fact_verdict"]["contradicted"]["precision"]["n"] == 0


def test_missed_brand_does_not_earn_the_rank_point():
    r = _exam([("a", _k2(rank=None), _k2(False))])
    assert r["status"]["i0"] == {"mention": "wrong", "recommend": "wrong", "rank": "wrong", "fact_extract": "right",
                                 "fact_verdict": None, "time_sensitive": None, "claims": None}


def test_span_pairs_need_more_than_half_overlap():
    assert pair_spans([_fact(0, 10)], [_fact(5, 15)]) == {}      # 正好一半不算
    assert pair_spans([_fact(0, 10)], [_fact(4, 14)]) == {0: 0}
    assert pair_spans([_fact(4, 10)], [_fact(0, 40)]) == {0: 0}  # 系统划了整句，也算找到了这条


def test_span_pairs_are_one_to_one():
    # 系统只给一整句，里面有两条说法：只能算找到一条
    assert len(pair_spans([_fact(0, 10), _fact(10, 20)], [_fact(0, 20)])) == 1
    # 两条系统说法都能对上第一条，要让第二条也配上
    assert pair_spans([_fact(0, 10), _fact(12, 20)], [_fact(0, 20), _fact(0, 9)]) == {0: 1, 1: 0}


def test_fact_extract_uses_both_sides():
    gold = _k2(facts=[_fact(0, 10), _fact(20, 30), _fact(40, 50)])
    out = _k2(facts=[_fact(0, 10), _fact(60, 70)])
    m = _exam([("a", gold, out), ("b", _k2(facts=[_fact(0, 5)]), _k2(facts=[_fact(0, 5)]))])["points"]["fact_extract"]
    assert (m["precision"]["k"], m["precision"]["n"]) == (2, 3)
    assert (m["recall"]["k"], m["recall"]["n"]) == (2, 4)
    assert (m["k"], m["n"]) == (4, 7)  # 两边共 7 条，其中 4 条互相对得上
    assert m["value"] == pytest.approx(4 / 7, abs=1e-4)
    assert m["items"] == {"right": 1, "wrong": 1, "unavailable": 0}


def test_fact_verdict_and_contradiction_rates():
    gold = _k2(facts=[_fact(0, 10, "supported"), _fact(20, 30, "contradicted", error_type="confusion"),
                      _fact(40, 50, "contradicted", error_type="factual"), _fact(60, 70, "unverified")])
    out = _k2(facts=[_fact(0, 10, "contradicted"),                             # 冤枉
                     _fact(20, 30, "contradicted", error_type="factual"),      # 判对，类型填错
                     _fact(60, 70, "unverified"), _fact(80, 90, "contradicted")])  # 多报一条矛盾
    m = _exam([("a", gold, out)])["points"]["fact_verdict"]
    assert (m["k"], m["n"], m["unjudged"]) == (2, 4, 1)
    assert (m["contradicted"]["precision"]["k"], m["contradicted"]["precision"]["n"]) == (1, 3)
    assert (m["contradicted"]["recall"]["k"], m["contradicted"]["recall"]["n"]) == (1, 2)
    assert (m["error_type"]["k"], m["error_type"]["n"]) == (0, 1)


def test_time_sensitive_claims_stay_out_of_main_scores():
    gold = _k2(facts=[_fact(0, 10, "contradicted", time_sensitive=True), _fact(20, 30, "supported")])
    out = _k2(facts=[_fact(0, 10, "supported"), _fact(20, 30, "supported")])
    r = _exam([("a", gold, out)])
    assert r["points"]["fact_verdict"]["value"] == 1.0 and r["points"]["fact_verdict"]["n"] == 1
    assert (r["points"]["fact_extract"]["k"], r["points"]["fact_extract"]["n"]) == (2, 2)
    assert (r["time_sensitive"]["k"], r["time_sensitive"]["n"]) == (0, 1)
    assert r["status"]["i0"]["fact_verdict"] == "right" and r["status"]["i0"]["time_sensitive"] == "wrong"


def test_status_keeps_every_claim_so_one_wrong_claim_does_not_hide_the_rest():
    gold = _k2(facts=[_fact(0, 10, "supported"), _fact(20, 30, "contradicted"), _fact(40, 50, "supported", time_sensitive=True)])
    out = _k2(facts=[_fact(0, 10, "supported"), _fact(20, 30, "unverified"), _fact(40, 50, "supported")])
    r = _exam([("a", gold, out), ("b", gold, {**out, "facts": UNAVAILABLE}), ("c", _k2(), _k2())])
    assert [r["status"][i]["claims"] for i in ("i0", "i1", "i2")] == ["101", "000", None]


def test_facts_not_measured_is_wrong_and_counted_apart():
    r = _exam([("a", _k2(facts=[_fact(0, 10, "unverified")]), {**_k2(), "facts": UNAVAILABLE}),
               ("b", _k2(), _k2())])
    assert r["points"]["fact_verdict"]["value"] == 0.0
    assert r["points"]["fact_verdict"]["items"] == {"right": 0, "wrong": 0, "unavailable": 1}
    assert r["points"]["fact_extract"]["items"] == {"right": 1, "wrong": 0, "unavailable": 1}


def test_given_claims_do_not_count_as_extraction():
    """说法是题目给的，系统没有自己找：抽取这一项只能写没测到，不能算全对。"""
    facts = [_fact(0, 10, "supported")]
    r = _exam([("a", _k2(facts=facts), {**_k2(facts=facts), "facts_given": True})])
    assert r["points"]["fact_extract"]["items"] == {"right": 0, "wrong": 0, "unavailable": 1}
    assert r["points"]["fact_extract"]["value"] == 0.0
    assert r["points"]["fact_verdict"]["value"] == 1.0


def test_interval_resamples_groups_with_fixed_seed():
    rows = [(f"g{n // 4}", _k2(), _k2(n % 8 < 5)) for n in range(40)]
    a, b = _exam(rows)["points"]["mention"], _exam(list(reversed(rows)))["points"]["mention"]
    assert a["ci"] == b["ci"]                       # 固定种子，和题目先后顺序无关
    assert a["ci"][0] < a["value"] < a["ci"][1]
    # 同一个问题的 4 条要整组抽：组内完全相同时，区间应比把 40 条当独立样本宽
    same = [(f"g{n // 4}", _k2(), _k2(n // 4 % 2 == 0)) for n in range(40)]
    alone = [(f"g{n}", _k2(), _k2(n // 4 % 2 == 0)) for n in range(40)]
    width = lambda r: r["points"]["mention"]["ci"][1] - r["points"]["mention"]["ci"][0]  # noqa: E731
    assert width(_exam(same)) > 1.5 * width(_exam(alone))


def test_interval_is_null_for_one_group_and_not_zero_width_when_all_right():
    assert _exam([("a", _k2(), _k2()), ("a", _k2(), _k2())])["points"]["mention"]["ci"] is None
    lo, hi = _exam([(f"g{n}", _k2(), _k2()) for n in range(10)])["points"]["mention"]["ci"]
    assert lo < 0.8 and hi == 1.0


def test_no_items_gives_null_not_zero():
    r = _exam([])
    assert r["n_items"] == 0
    assert all(p["value"] is None and p["n"] == 0 and p["ci"] is None for p in r["points"].values())


def test_points_the_two_ais_dispute_are_not_scored():
    """两个 AI 说不拢的没有标准答案：推荐、位次不计；那条说法系统判成什么都不加分也不扣分。"""
    gold = {**_k2(rank=1, facts=[_fact(0, 10, "supported"), _fact(20, 30, "contradicted", disputed=True)]),
            "skip": ["recommend", "rank"]}
    for verdict in ("supported", "contradicted"):
        out = _exam([("q", gold, _k2(recommend="recommend", rank=3, facts=[_fact(0, 10, "supported"), _fact(20, 30, verdict)]))])
        p, st = out["points"], out["status"]["i0"]
        assert p["recommend"]["n"] == p["rank"]["n"] == 0 and st["recommend"] is None
        assert (p["fact_verdict"]["k"], p["fact_verdict"]["n"], p["fact_extract"]["value"], st["claims"]) == (1, 1, 1.0, "1-")
        assert p["fact_verdict"]["contradicted"]["precision"]["n"] == 0


def test_error_type_is_not_compared_when_the_ais_dispute_it():
    gold = _k2(facts=[_fact(0, 10, "contradicted", disputed=False)])
    out = _exam([("q", gold, _k2(facts=[_fact(0, 10, "contradicted", error_type="outdated")]))])
    assert out["points"]["fact_verdict"]["error_type"]["n"] == 0
