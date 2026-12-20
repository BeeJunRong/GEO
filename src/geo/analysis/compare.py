"""对比上期（M4）：delta 总分/提及率/位次。确定性规则，非模型。docs/09 §2。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col


def _round_stats(version: str, platform: str, round_no: int) -> dict[str, Any]:
    snaps = list(col("eval_snapshots").find({
        "question_set_version": version, "platform": platform, "collect_round": round_no,
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": {"$ne": True},
    }))
    sc = {s["snapshot_id"]: s for s in col("scores").find({"rule_version": "r1"})}
    totals, mentions, ranks = [], [], []
    for s in snaps:
        score = sc.get(s["_id"])
        if score:
            totals.append(score["total_score"])
        mentions.append(bool(s.get("mentions_brand")))
        if s.get("brand_rank") is not None:
            ranks.append(s["brand_rank"])
    n = len(snaps) or 1
    return {
        "round": round_no, "n": len(snaps),
        "avg_total": round(sum(totals) / len(totals), 4) if totals else None,
        "mention_rate": round(sum(1 for m in mentions if m) / n, 4) if mentions else None,
        "avg_rank": round(sum(ranks) / len(ranks), 3) if ranks else None,
    }


def compare_rounds(version: str, platform: str, cur_round: int, base_round: int,
                   save: bool = True) -> dict[str, Any]:
    cur = _round_stats(version, platform, cur_round)
    base = _round_stats(version, platform, base_round)

    def d(key: str):
        a, b = cur[key], base[key]
        return None if (a is None or b is None) else round(a - b, 4)

    comp = {
        "version": version, "platform": platform,
        "base_round": base_round, "cur_round": cur_round,
        "delta_total": d("avg_total"), "delta_mention": d("mention_rate"), "delta_rank": d("avg_rank"),
        "base": base, "cur": cur, "created_at": datetime.now(timezone.utc),
    }
    if save:
        comp["comparison_id"] = f"cmp-{uuid.uuid4().hex[:8]}"
        col("retest_comparisons").insert_one(comp)
    return comp