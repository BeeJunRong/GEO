"""按产品/轮次导出可独立复算的 JSONL，不改变统计口径。"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from bson import ObjectId

from ..db import col
from ..scoring.engine import RULE_VERSION
from ..utils.snapshots import latest_round, round_filter, valid_snapshots


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return value


def export_jsonl(version: str, platform: str, *, product_id: str,
                 collect_round: int | None = None) -> tuple[str, int, int]:
    """返回 (JSONL text, actual round, row count).

    每行同时包含独立复算脚本需要的 questionId/questionText/engine/answerText，
    以及产品隔离、轮次、重复序号、原始元数据和当前 rule_version 分数。
    """
    round_no = collect_round or latest_round(version, platform, product_id) or 1
    query: dict[str, Any] = {
        "question_set_version": version,
        "platform": platform,
        "collect_round": round_filter(round_no),
        "collect_path": "c_web",
        "scoring_eligible": True,
        "is_sample": {"$ne": True},
        "product_id": product_id,
    }
    rows: list[dict[str, Any]] = []
    for snapshot, question in valid_snapshots(query):
        score = col("scores").find_one({
            "snapshot_id": snapshot.get("_id"), "rule_version": RULE_VERSION,
            "product_id": product_id,
        })
        qid = snapshot.get("question_id")
        qtext = (question or {}).get("text")
        row = {
            # Independent recompute contract (tools/recompute_visibility.py).
            "questionId": qid,
            "questionText": qtext,
            "engine": platform,
            "answerText": snapshot.get("raw_answer_full") or "",
            # Traceability and product/channel/repeat scope.
            "product_id": product_id,
            "question_set_version": version,
            "question_id": qid,
            "snapshot_id": str(snapshot.get("_id")),
            "platform": platform,
            "collect_path": snapshot.get("collect_path"),
            "collect_round": snapshot.get("collect_round") or 1,
            "repeat_idx": snapshot.get("repeat_idx") or 1,
            "collected_at": _json_value(snapshot.get("collected_at")),
            "model_or_product_version": snapshot.get("model_or_product_version"),
            "collect_method": snapshot.get("collect_method"),
            "cited_urls": _json_value(snapshot.get("cited_urls") or []),
            "mentions_brand": snapshot.get("mentions_brand"),
            "brand_rank": snapshot.get("brand_rank"),
            "intent_layer": (question or {}).get("intent_layer"),
            "contains_brand_word": (question or {}).get("contains_brand_word"),
            "rule_version": RULE_VERSION,
            "score": _json_value(score),
        }
        rows.append(row)

    rows.sort(key=lambda r: (str(r.get("questionId")), r.get("repeat_idx") or 1, r.get("snapshot_id") or ""))
    text = "\n".join(json.dumps(_json_value(row), ensure_ascii=False) for row in rows)
    if rows:
        text += "\n"
    return text, round_no, len(rows)
