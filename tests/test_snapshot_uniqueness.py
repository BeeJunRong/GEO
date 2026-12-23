"""快照重复键由唯一索引兜底，写入冲突时重试下一个 repeat_idx。"""
from __future__ import annotations

import pytest
from pymongo.errors import DuplicateKeyError

from geo.collector import doubao
from geo.db import col
from geo.utils.snapshots import ensure_snapshot_indexes

PID = "p-snapshot-unique"


def _product_and_question() -> None:
    col("products").insert_one({"product_id": PID, "name": "唯一品牌"})
    col("questions").insert_one({
        "question_id": "q-unique", "question_set_version": "formal", "product_id": PID,
        "text": "唯一品牌怎么样", "frozen": True,
    })


def _save() -> dict:
    return doubao._build_and_save(
        {"question_id": "q-unique", "question_set_version": "formal", "product_id": PID},
        "唯一品牌不错", [], 1,
    )


def test_unique_index_rejects_duplicate_repeat_key() -> None:
    _product_and_question()
    first = _save()
    duplicate = {k: v for k, v in first.items() if k != "_id"}
    with pytest.raises(DuplicateKeyError):
        col("eval_snapshots").insert_one(duplicate)
    assert col("eval_snapshots").count_documents({"question_id": "q-unique"}) == 1


def test_duplicate_write_retries_next_repeat(monkeypatch) -> None:
    _product_and_question()
    col("eval_snapshots").insert_one({
        "product_id": PID, "question_set_version": "formal", "question_id": "q-unique",
        "platform": "doubao", "collect_path": "c_web", "collect_round": 1, "repeat_idx": 1,
        "raw_answer_full": "旧回答",
    })
    ensure_snapshot_indexes()
    values = iter([1, 2])
    monkeypatch.setattr(doubao, "next_repeat_idx", lambda *args, **kwargs: next(values))

    saved = _save()
    assert saved["repeat_idx"] == 2
    assert col("eval_snapshots").count_documents({"question_id": "q-unique"}) == 2
