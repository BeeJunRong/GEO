"""一致性：各考点的一致率和 Cohen's κ。数字都能手算。"""
from __future__ import annotations

from geo.evalset.agreement import agreement, pair_claims, same_answer


def _claim(start: int, end: int, verdict: str = "supported") -> dict:
    return {"span": "x" * (end - start), "start": start, "end": end, "verdict": verdict,
            "error_type": None, "fact_id": None, "time_sensitive": False}


def _label(item: str, mentioned: bool = True, recommend: str | None = "recommend", rank: int | None = 1,
           facts: list | None = None, **extra) -> dict:
    if not mentioned:
        recommend, rank = None, None
    return {"item_id": item, "skipped": False, "seq": 1, **extra,
            "answer": {"mentioned": mentioned, "recommend": recommend, "rank": rank, "facts": facts or []}}


def test_mention_rate_and_kappa():
    a = [_label("1"), _label("2"), _label("3", False), _label("4", False)]
    b = [_label("1"), _label("2", False), _label("3", False), _label("4", False)]
    m = agreement(a, b)["mention"]
    # 一致 3/4；碰巧一致 0.5*0.25 + 0.5*0.75 = 0.5；κ = (0.75-0.5)/0.5
    assert m == {"n": 4, "agree": 3, "rate": 0.75, "kappa": 0.5}


def test_recommend_and_rank_only_where_both_mention():
    a = [_label("1", rank=1), _label("2", recommend="negative", rank=None), _label("3", False)]
    b = [_label("1", rank=2), _label("2", recommend="negative", rank=None), _label("3")]
    r = agreement(a, b)
    assert (r["n"], r["recommend"]["n"], r["recommend"]["agree"]) == (3, 2, 2)
    assert (r["rank"]["n"], r["rank"]["agree"], r["rank"]["rate"]) == (2, 1, 0.5)


def test_kappa_is_empty_when_only_one_answer_is_used():
    r = agreement([_label("1"), _label("2")], [_label("1"), _label("2")])
    assert r["mention"]["rate"] == 1.0 and r["mention"]["kappa"] is None  # 0/0，不写成 0 或 1


def test_claims_and_verdicts():
    a = [_label("1", facts=[_claim(0, 10), _claim(20, 30, "contradicted"), _claim(50, 60)])]
    b = [_label("1", facts=[_claim(1, 11), _claim(20, 30, "unverified")])]
    r = agreement(a, b)
    assert (r["fact_extract"]["n"], r["fact_extract"]["agree"]) == (3, 2)  # 两边合起来 3 条，都找到的 2 条
    assert r["fact_extract"]["kappa"] is None
    assert (r["fact_verdict"]["n"], r["fact_verdict"]["agree"]) == (2, 1)


def test_no_data_is_none_not_zero():
    r = agreement([], [_label("1")])
    assert r["n"] == 0
    for point in ("mention", "recommend", "rank", "fact_extract", "fact_verdict"):
        assert r[point] == {"n": 0, "agree": 0, "rate": None, "kappa": None}


def test_skipped_and_unmarked_claims_are_left_out():
    skipped = {"item_id": "1", "skipped": True, "answer": None, "seq": 1}
    assert agreement([skipped], [_label("1")])["n"] == 0
    later = _label("2")
    later["answer"]["facts"] = None  # 事实库还没固定，说法没标
    r = agreement([later], [_label("2", facts=[_claim(0, 5)])])
    assert r["mention"]["n"] == 1 and r["fact_extract"]["n"] == 0


def test_pairing_needs_more_than_half_and_is_one_to_one():
    assert pair_claims([_claim(0, 10)], [_claim(5, 15)]) == []  # 正好一半不算
    assert len(pair_claims([_claim(0, 10)], [_claim(4, 14)])) == 1
    pairs = pair_claims([_claim(0, 10)], [_claim(0, 9), _claim(0, 10)])
    assert [(x["end"], y["end"]) for x, y in pairs] == [(10, 10)]  # 选重叠最多的那条
    # 一个人划整句、一个人划半句，算同一条；但一整句只抵一条
    assert len(pair_claims([_claim(0, 40)], [_claim(0, 8), _claim(20, 30)])) == 1


def test_pairing_finds_as_many_pairs_as_possible():
    """只挑重叠最大的先配，会占掉别人唯一能配的那条，把一致算成不一致。"""
    a, b = [_claim(0, 10), _claim(6, 20)], [_claim(4, 12), _claim(0, 5)]
    assert [(x["start"], y["start"]) for x, y in pair_claims(a, b)] == [(0, 0), (6, 4)]


def test_same_answer():
    one = _label("1", facts=[_claim(0, 10), _claim(20, 30)])["answer"]
    moved = _label("1", facts=[_claim(20, 30), _claim(0, 9)])["answer"]
    assert same_answer(one, moved)  # 顺序不同、边界差一个字，仍算一样
    assert not same_answer(one, _label("1", facts=[_claim(0, 10)])["answer"])
    assert not same_answer(one, _label("1", facts=[_claim(0, 10), _claim(20, 30, "unverified")])["answer"])
    assert not same_answer(one, _label("1", rank=2, facts=one["facts"])["answer"])
