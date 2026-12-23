"""报表诊断口径：综合分降级、通道可见、稳定性可计算。"""
from __future__ import annotations

from geo.report import generator


def _rows(values: list[int]) -> list[dict]:
    return [
        {"snapshot": {"question_id": "q1"}, "score": {"dimensions": {"mention": {"score": float(v)}}}}
        for v in values
    ]


def test_stability_uses_max_mention_or_non_mention_rate() -> None:
    assert generator._reliability(_rows([1, 0, 1, 0, 1]))["stability"] == 0.6
    assert generator._reliability(_rows([0, 0, 0, 0, 0]))["stability"] == 1.0
    assert generator._reliability([])["stability"] is None


def test_report_marks_diagnostic_index_channel_and_stability() -> None:
    html = generator.render_html([], "zh", "测试品牌", False, {"natural": 0, "branded": 0}, 1)
    assert "GEO诊断指数（非主指标）" in html
    assert "采集通道" in html
    assert "平均稳定性" in html


def test_report_has_intent_layer_rates_with_intervals() -> None:
    def row(qid: str, mentioned: bool) -> dict:
        return {
            "question": {"question_id": qid, "text": qid, "intent_layer": "A", "contains_brand_word": False},
            "snapshot": {"question_id": qid, "platform": "doubao", "collect_path": "c_web",
                         "collected_at": "2026-12-22", "cited_urls": []},
            "score": {"dimensions": {"mention": {"score": float(mentioned)}}, "acc_items": [], "total_score": 0.0},
        }

    html = generator.render_html(
        [row("q1", True), row("q2", False)], "zh", "测试品牌", False,
        {"natural": 2, "branded": 0}, 1,
    )
    assert "意图层分层明细" in html
    assert "1/2 = 50.0%" in html
    assert "<td>A</td>" in html
