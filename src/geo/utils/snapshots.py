"""可进入统计的快照：打分、报表、诊断、复测对比统一从这里取，口径一致。

排除两类：空回答（验证码或超时，没采到）；对应问句已软删除。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..db import col
from .soft_delete import live


def valid_snapshots(query: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """返回 [(快照, 问句)]。问句库里完全查不到该题时问句为 None，快照仍保留。"""
    snaps = [s for s in col("eval_snapshots").find(live(query))
             if (s.get("raw_answer_full") or "").strip()]
    by_id: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for q in col("questions").find({"question_id": {"$in": [s.get("question_id") for s in snaps]}}):
        by_id[q["question_id"]].append(q)

    out: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for s in snaps:
        docs = [q for q in by_id[s.get("question_id")]
                if q.get("product_id") in (s.get("product_id"), None)]
        docs = [q for q in docs if q.get("question_set_version") == s.get("question_set_version")] or docs
        alive = [q for q in docs if not q.get("deleted_at")]
        if alive:
            out.append((s, alive[0]))
        elif not docs:
            out.append((s, None))
    return out


def is_brand_question(question: dict[str, Any] | None) -> bool:
    """问句本身含品牌名（回答几乎必然提及，不能计入自然提及率）。"""
    return bool((question or {}).get("contains_brand_word"))
