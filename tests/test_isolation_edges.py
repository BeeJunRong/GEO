"""同 ID 不同产品不能串数据；历史缺问句的快照仍可保留。"""
from __future__ import annotations

from datetime import datetime, timezone

from geo.db import col
from geo.utils.snapshots import valid_snapshots

PID = "p-mine"
OTHER = "p-other"


def _snapshot(question_id: str, product_id: str = PID) -> None:
    col("eval_snapshots").insert_one({
        "question_id": question_id, "question_set_version": "formal", "product_id": product_id,
        "raw_answer_full": "答案原文", "platform": "doubao", "collect_path": "c_web",
        "scoring_eligible": True,
    })


def test_other_product_question_is_not_borrowed() -> None:
    col("questions").insert_one({
        "question_id": "q-shared", "question_set_version": "formal", "product_id": OTHER,
        "text": "其他产品的私有问句", "contains_brand_word": True,
    })
    _snapshot("q-shared")
    assert valid_snapshots({"product_id": PID}) == []


def test_missing_legacy_question_is_preserved_but_deleted_is_excluded() -> None:
    _snapshot("q-missing")
    rows = valid_snapshots({"product_id": PID})
    assert len(rows) == 1 and rows[0][1] is None

    col("questions").insert_one({
        "question_id": "q-deleted", "question_set_version": "formal", "product_id": PID,
        "text": "已删除", "deleted_at": datetime.now(timezone.utc),
    })
    _snapshot("q-deleted")
    assert all(s["question_id"] != "q-deleted" for s, _ in valid_snapshots({"product_id": PID}))
