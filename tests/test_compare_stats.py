"""复测比较必须同时保留 delta 和 Wilson 区间判定。"""
from __future__ import annotations

from datetime import datetime, timezone

from geo.analysis.compare import compare_rounds
from geo.db import col

PID = "p-compare-stats"


def _rounds(n: int, base_mentioned: bool, cur_mentioned: bool) -> None:
    col("products").insert_one({"product_id": PID, "name": "比较品牌"})
    for i in range(n):
        qid = f"q-{i}"
        col("questions").insert_one({
            "question_id": qid, "question_set_version": "formal", "product_id": PID,
            "text": f"比较问题{i}", "frozen": True, "contains_brand_word": False,
        })
        for round_no, mentioned in ((1, base_mentioned), (2, cur_mentioned)):
            col("eval_snapshots").insert_one({
                "question_id": qid, "question_set_version": "formal", "product_id": PID,
                "platform": "doubao", "collect_path": "c_web", "scoring_eligible": True,
                "is_sample": False, "collect_round": round_no, "repeat_idx": 1,
                "raw_answer_full": "完整回答", "mentions_brand": mentioned,
                "collected_at": datetime.now(timezone.utc), "collect_method": "test",
                "model_or_product_version": "未验证",
            })


def test_non_overlapping_intervals_are_significant() -> None:
    _rounds(20, True, False)
    result = compare_rounds("formal", "doubao", 2, 1, product_id=PID, save=False)
    assert result["delta_mention"] == -1.0
    assert result["change_status"] == "significant"
    assert result["change_label"] == "显著变化"
    assert result["base"]["mention_ci"] is not None
    assert result["cur"]["mention_ci"] is not None


def test_overlapping_intervals_are_not_detected() -> None:
    _rounds(1, True, False)
    result = compare_rounds("formal", "doubao", 2, 1, product_id=PID, save=False)
    assert result["delta_mention"] == -1.0
    assert result["change_status"] == "not_detected"
    assert result["change_label"] == "未检出变化"


def test_empty_round_has_insufficient_data_not_significant_claim() -> None:
    col("products").insert_one({"product_id": PID, "name": "比较品牌"})
    result = compare_rounds("formal", "doubao", 2, 1, product_id=PID, save=False)
    assert result["change_status"] == "insufficient_data"
    assert result["delta_mention"] is None
