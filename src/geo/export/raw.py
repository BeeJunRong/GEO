"""导出一轮采集的原始回答，一行一条 JSON。

范围和报表完全一样（同一平台、同一轮，不含空回答、示例数据和已删问句），
所以 tools/recompute_visibility.py 读这份文件，应当算出和报表相同的提及率。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..report.generator import collect_run_data
from ..utils.snapshots import is_brand_question, strategy_of


def raw_rows(version: str, platform: str, *, product_id: str, collect_round: int | None = None) -> list[dict[str, Any]]:
    """collect_round 不填取最新一轮。前四个字段名是复算脚本认的，不能改。"""
    return [_row(r["snapshot"], r["question"]) for r in
            collect_run_data(version, platform, product_id=product_id, collect_round=collect_round)]


def _row(s: dict[str, Any], q: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "questionId": s["question_id"], "questionText": (q or {}).get("text") or "", "engine": s["platform"],
        "answerText": s["raw_answer_full"],
        "snapshotId": str(s["_id"]), "channel": s["collect_path"], "questionSet": s["question_set_version"],
        "round": s.get("collect_round") or 1, "repeat": s.get("repeat_idx") or 1,
        "containsBrandWord": is_brand_question(q), "strategy": strategy_of(q), "model": s.get("model_or_product_version") or "未知",
        "collectedAt": _utc(s.get("collected_at")), "collectMethod": s.get("collect_method"),
        "citedUrls": s.get("cited_urls") or [], "citedUrlsStatus": s.get("cited_urls_status"),
    }


def _utc(at: datetime | None) -> str | None:
    """库里读出来的时间是 UTC，但不带时区标记，导出时补上。"""
    return at and (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).isoformat()
