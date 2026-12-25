"""内部报表：没测到的维度不计入平均；推荐率用随机抽检校正；常驻来源。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from geo.db import col
from geo.report import generator

AT = datetime(2026, 12, 20, 4, tzinfo=timezone.utc)


def _row(i, mentioned=True, rank=1, category="recommend", sample=False, review=None, brand=False, qid=None):
    dims = {"mention": {"score": float(mentioned), "weight": 0.35}}
    if rank is not None:
        dims["rank_pr"] = {"score": 1.0 / rank if mentioned else 0.0, "rank": rank if mentioned else 0, "weight": 0.25}
    if category:
        dims["recommend"] = {"score": 0.7, "category": category if mentioned else "not_mentioned", "weight": 0.25}
    score = {"dimensions": dims, "acc_items": [], "total_score": 0.8, "sample_flag": sample, "computed_at": AT}
    if rank is None:
        score["rank_status"] = "unavailable"
    if review:
        score["manual_review"] = {"reviewed_at": AT + timedelta(days=1), **review}
    return {"question": {"text": "虚构问题", "contains_brand_word": brand}, "score": score,
            "snapshot": {"_id": f"s{i}", "question_id": qid or f"q{i}", "platform": "doubao",
                         "question_set_version": "formal", "cited_urls": [], "collected_at": AT}}


def _html(rows):
    return generator.render_html(rows, "zh", "星澜", False, {"natural": len(rows), "branded": 0}, 1)


# ---- 没测到的维度 ----
def test_missing_dimension_is_not_counted_as_zero():
    st = generator._stats([_row(1, rank=1), _row(2, rank=2), _row(3, rank=None)])
    assert st["pr"] == 0.75 and st["pr_missing"] == 1
    assert generator._stats([_row(1, rank=None)])["pr"] is None


def test_report_says_not_measured():
    html = _html([_row(1, rank=1), _row(2, rank=None)])
    assert "没测到" in html and "1 条没测到位次，不计入平均" in html


# ---- 推荐率校正 ----
def _sampled(n_agree, n_wrong, wrong="neutral"):
    """已抽检：n_agree 条同意机器，n_wrong 条改成 wrong。一半回答没被推荐，模型才有区分度。"""
    rows = [_row(i, category="recommend" if i % 2 else "neutral", sample=True, review={"agree": True})
            for i in range(n_agree)]
    return rows + [_row(1000 + i, sample=True, review={"agree": False, "category": wrong}) for i in range(n_wrong)]


def test_recommend_corrected_with_random_sample():
    rows = _sampled(36, 4) + [_row(2000 + i, category="recommend" if i % 2 else "neutral") for i in range(160)]
    c = generator._recommend_check(rows)
    assert c["n_labeled"] == 40 and c["reason"] is None
    assert c["corrected"] == pytest.approx(c["raw"] - 0.1)
    assert "校正后" in _html(rows) and "随机抽检 40 条" in _html(rows)


@pytest.mark.parametrize("extra,why", [
    ([_row(3000, sample=True)], "抽检还没做完"),                                     # 只看完一部分就不是随机样本
    ([_row(3000, sample=True, review={"agree": False})], "没有写明正确的推荐档位"),
    ([_row(3000, sample=True, review={"agree": False, "category": "不认识的档位"})], "没有写明正确的推荐档位"),
    ([_row(3000, sample=True, review={"agree": True, "reviewed_at": AT - timedelta(days=1)})], "抽检还没做完")])
def test_recommend_not_corrected_when_sample_incomplete(extra, why):
    c = generator._recommend_check(_sampled(30, 0) + extra)
    assert c["corrected"] is None and why in c["reason"]


def test_recommend_not_corrected_when_sample_small():
    c = generator._recommend_check(_sampled(10, 0))
    assert c["corrected"] is None and "至少要 20 条" in c["reason"]
    assert generator._recommend_check([_row(1)])["reason"]
    assert generator._recommend_check([]) == {"raw": None, "corrected": None, "ci": None, "n_labeled": 0,
                                              "reason": "没有数据"}


def test_recommend_falls_back_to_human_only_when_model_is_poor():
    """模型和人工几乎无关时，校正不如只看人工结果（Lee 等 6.1）。"""
    rows = [_row(i, category="recommend" if i % 2 else "neutral", sample=True,
                 review={"agree": False, "category": "recommend" if i % 4 < 2 else "neutral"}) for i in range(40)]
    c = generator._recommend_check(rows)
    assert c["corrected"] is None and "20/40" in c["reason"]


def test_recommend_unmeasured_answers_are_left_out():
    c = generator._recommend_check(_sampled(30, 0) + [_row(5000 + i, category=None) for i in range(30)])
    assert c["raw"] == 0.5


# ---- 常驻来源、编号 ----
def test_internal_report_lists_resident_sites():
    rows = [_row(i, qid="q1") for i in range(5)]
    for r in rows[:4]:
        r["snapshot"]["cited_urls"] = ["https://a.example/1"]
    rows[4]["snapshot"]["cited_urls_status"] = "ok"  # 真的没有引用
    assert "a.example（4/5）" in _html(rows)
    assert "没有来源数据" in _html([_row(1)])


@pytest.fixture()
def product(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    for pid in ("p-1", "p-2"):
        col("products").insert_one({"product_id": pid, "name": f"品牌{pid}"})


def test_reports_generated_in_same_second_do_not_overwrite(product):
    """两个品牌同一秒出报表，文件名不能相同，否则一家会看到另一家的内容。"""
    a = generator.generate_report("formal", "doubao", language="zh", product_id="p-1")
    b = generator.generate_report("formal", "doubao", language="zh", product_id="p-2")
    assert a["run_id"] != b["run_id"] and a["html_path"] != b["html_path"]


def test_internal_report_is_marked_internal(product):
    generator.generate_report("formal", "doubao", language="zh", product_id="p-1")
    doc = col("report_runs").find_one({})
    assert doc["audience"] == "internal" and doc["review"]["status"] == "draft"
    assert "summary" in doc


def test_report_summary_separates_natural_and_branded():
    rows = [_row(1, mentioned=True), _row(2, mentioned=False), _row(3, mentioned=True, brand=True)]
    summary = generator.build_report_summary(rows)
    assert summary["k"] == 1 and summary["n"] == 2
    assert summary["natural"]["k_q"] == 1 and summary["natural"]["n_q"] == 2
    assert summary["branded"] == {"k": 1, "n": 1, "k_q": 1, "n_q": 1}


def _layer_row(layer: str, layer_score, *, scope="layered", status="ok", total=None):
    return {
        "question": {"intent_layer": layer, "contains_brand_word": layer == "G"},
        "snapshot": {"question_id": f"q-{layer}"},
        "score": {
            "dimensions": {"mention": {"score": 1.0}},
            "intent_layer": layer, "layer_score": layer_score,
            "score_scope": scope, "score_status": status, "coverage": 1.0,
            "core_missing": [], "total_score": total if total is not None else layer_score,
        },
    }


def test_report_summary_has_layer_scores_and_separate_f_baseline():
    rows = [
        _layer_row("A", 0.8), _layer_row("C", 0.6), _layer_row("G", 0.675),
        _layer_row("F", None, scope="common_sense_baseline", status="baseline_only", total=0.5),
    ]
    summary = generator.build_report_summary(rows)
    assert summary["layers"]["A"]["score"] == 0.8
    assert summary["layers"]["C"]["score"] == 0.6
    assert summary["layers"]["G"]["score"] == 0.675
    assert "F" not in summary["layers"]
    assert summary["composite"] == pytest.approx(0.675)
    assert summary["common_sense_baseline"] == {"n": 1, "score": 0.5}


def test_report_summary_marks_insufficient_core_coverage():
    rows = [_layer_row("A", None, status="insufficient_data"), _layer_row("C", 0.6)]
    summary = generator.build_report_summary(rows)
    assert summary["composite"] is None
    assert summary["composite_status"] == "insufficient_data"
    assert summary["composite_missing"] == ["A"]


def test_general_knowledge_answers_count_towards_the_mention_rate():
    """F 层不进综合分。提及率和回答页、走势用同一个口径，不能只在这里少几条。"""
    rows = [_layer_row("A", 0.8), _layer_row("F", None, scope="common_sense_baseline", status="baseline_only", total=0.5)]
    summary = generator.build_report_summary(rows)
    assert summary["n"] == 2 and summary["composite"] == 0.8


def test_other_ways_of_asking_stay_out_of_layer_scores():
    """场景问法、结构化问法单独出数，不混进分层分。"""
    scene = _layer_row("A", 0.2)
    scene["question"]["strategy"] = "scenario"
    summary = generator.build_report_summary([_layer_row("A", 0.8), scene])
    assert summary["layers"]["A"]["score"] == 0.8 and summary["layers"]["A"]["n"] == 1


def test_unmeasured_answers_do_not_drag_the_layer_score_down():
    """没测到排第几的都是提到了品牌的回答。直接丢掉就只剩没提到的，分会变成 0。"""
    lost = _layer_row("C", None, status="insufficient_data")
    absent = _layer_row("C", 0.0)
    absent["score"]["dimensions"]["mention"]["score"] = 0.0
    layer = generator.build_report_summary([lost, absent])["layers"]["C"]
    assert (layer["score"], layer["status"], layer["valid_n"]) == (None, "insufficient_data", 1)
    layer = generator.build_report_summary([lost, _layer_row("C", 0.6), absent, absent])["layers"]["C"]
    assert layer["score"] == 0.3  # 一半回答提到，提到的平均 0.6


def test_report_shows_the_weights_really_used():
    html = _html([_row(1)])
    assert "推荐排行：30/45/25/—" in html and "0.35·MR" not in html
