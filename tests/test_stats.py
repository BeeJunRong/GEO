"""统计函数：通俗说法、提及计数、小样本校正。覆盖率用固定种子的模拟数据检查。"""
from __future__ import annotations

import random

import pytest

from geo.utils.stats import per_hundred, percent, ppi_helps, ppi_rate, tally, wilson


def test_percent_never_rounds_to_all_or_none():
    assert [percent(1, 2), percent(0, 9), percent(9, 9)] == ["50%", "0%", "100%"]
    assert [percent(249, 250), percent(1, 250)] == ["99.6%", "0.4%"]


def test_percent_rounds_half_up_like_the_pages():
    """正好一半时进位，和前端 api.ts 一样；不然报表写 12%，列表写 13%。"""
    assert [percent(1, 8), percent(25, 200), percent(5, 8), percent(3, 8)] == ["13%", "13%", "63%", "38%"]
    assert percent(1, 400) == "0.3%"


# ---- 区间的通俗说法 ----
def test_per_hundred():
    assert per_hundred(wilson(90, 250)) == (30, 42)
    assert per_hundred(wilson(0, 50)) == (0, 7)
    assert per_hundred(wilson(5, 5)) == (57, 100)


def test_per_hundred_never_claims_certainty():
    """样本再多也只是抽样，不能写成「0 到 0 次」或「100 到 100 次」。"""
    assert per_hundred(wilson(0, 5000)) == (0, 1)
    assert per_hundred(wilson(5000, 5000)) == (99, 100)


def test_tally_counts_answers_and_questions():
    t = tally([("q1", True), ("q1", False), ("q2", False), ("q2", False), ("q3", True)])
    assert t == {"k": 2, "n": 5, "k_q": 2, "n_q": 3, "min_rep": 1, "max_rep": 2, "unstable": 1}
    assert tally([]) == {"k": 0, "n": 0, "k_q": 0, "n_q": 0, "min_rep": 0, "max_rep": 0, "unstable": 0}


# ---- 小样本校正 ----
def test_ppi_matches_worked_example():
    """13 号文档 2.2 的例子：模型 40%，抽 100 条人工 33%、模型 38%，校正后 35%。"""
    labeled_model = [1] * 38 + [0] * 62
    labeled_human = [1] * 33 + [0] * 67
    rest = [1] * 162 + [0] * 238
    r = ppi_rate(labeled_model + rest, labeled_model, labeled_human)
    assert set(r) == {"raw", "corrected", "ci", "n_labeled"}
    assert (r["raw"], r["n_labeled"]) == (0.4, 100)
    assert r["corrected"] == pytest.approx(0.35)
    assert r["ci"][0] < 0.35 < r["ci"][1]


def test_ppi_without_labels_or_data():
    assert ppi_rate([1, 0], [], []) == {"raw": 0.5, "corrected": None, "ci": None, "n_labeled": 0}
    assert ppi_rate([], [], []) == {"raw": None, "corrected": None, "ci": None, "n_labeled": 0}


def test_ppi_all_labeled_equals_human_rate():
    model, human = [1, 1, 0, 0] * 10, [1, 0, 0, 0] * 10
    assert ppi_rate(model, model, human)["corrected"] == pytest.approx(0.25)


def test_ppi_stays_between_zero_and_one():
    r = ppi_rate([1] * 20, [1] * 20, [1] * 20)
    assert r["corrected"] == 1.0 and 0 < r["ci"][0] < 1 and r["ci"][1] == 1.0
    assert ppi_rate([0] * 90 + [1] * 10, [1] * 10, [0] * 10)["corrected"] == 0.0


def test_ppi_perfect_agreement_still_has_width():
    """20 条全对不等于模型没有错，区间不能缩成只剩抽样误差。"""
    model = [1, 0] * 100
    lo, hi = ppi_rate(model, model[:20], model[:20])["ci"]
    assert hi - lo > 0.16


@pytest.mark.parametrize("args", [([1, 0], [1], [1, 0]), ([1], [1, 0], [1, 0])])
def test_ppi_rejects_mismatched_input(args):
    with pytest.raises(ValueError):
        ppi_rate(*args)


def _coverage(rate, sens, spec, n_all, n_lab, times, seed):
    rng = random.Random(seed)
    hit = 0
    for _ in range(times):
        human = [rng.random() < rate for _ in range(n_all)]
        model = [rng.random() < (sens if h else 1 - spec) for h in human]
        r = ppi_rate(model, model[:n_lab], human[:n_lab])  # 每条独立同分布，取前面若干条等于随机抽
        hit += r["ci"][0] <= rate <= r["ci"][1]
    return hit / times


@pytest.mark.parametrize("rate,sens,spec,n_all,n_lab", [
    (0.3, 0.9, 0.9, 500, 100), (0.1, 0.9, 0.95, 500, 100), (0.5, 0.7, 0.7, 250, 50),
    (0.8, 0.9, 0.8, 250, 50), (0.3, 0.8, 0.9, 250, 25)])
def test_ppi_interval_covers_about_95_percent(rate, sens, spec, n_all, n_lab):
    assert 0.93 <= _coverage(rate, sens, spec, n_all, n_lab, times=1500, seed=20261222) <= 0.985


def test_ppi_corrects_model_bias():
    """模型偏高时，不校正的区间几乎盖不住真实值，校正后可以。"""
    rng = random.Random(7)
    raw_hit = 0
    for _ in range(300):
        human = [rng.random() < 0.2 for _ in range(500)]
        model = [rng.random() < (0.9 if h else 0.25) for h in human]
        lo, hi = wilson(sum(model), 500)
        raw_hit += lo <= 0.2 <= hi
    assert raw_hit / 300 < 0.05
    assert _coverage(0.2, 0.9, 0.75, 500, 100, times=600, seed=7) > 0.93


def test_ppi_helps_only_when_model_is_informative():
    human = [1] * 10 + [0] * 10
    assert ppi_helps(human, human)
    assert not ppi_helps([1, 0] * 10, human)       # 和人工毫无关系
    assert not ppi_helps([1] * 20, human)          # 模型全判一样，没有信息
