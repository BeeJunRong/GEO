"""对比上期（M4）：delta + Wilson 区间判定，确定性规则，非模型。

主指标只算不含品牌名的问句；含品牌名的问句单列在 base/cur 的 branded 里。
只比两轮都采到的问句：某一轮只抽了部分题时，题目不同不能直接比。
delta 仅作描述，是否“显著变化”必须看区间重叠，不能单看 delta。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..scoring.engine import RULE_VERSION
from ..stats import comparison_status, rate_summary
from ..utils.snapshots import is_brand_question, round_filter, valid_snapshots


def _round_pairs(version: str, platform: str, round_no: int, product_id: str) -> list[tuple]:
    return valid_snapshots({
        "question_set_version": version, "platform": platform, "collect_round": round_filter(round_no),
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": {"$ne": True},
        "product_id": product_id,
    })


def _round_stats(pairs: list[tuple], round_no: int, product_id: str) -> dict[str, Any]:
    sc = {s["snapshot_id"]: s for s in
          col("scores").find({"rule_version": RULE_VERSION, "product_id": product_id})}
    natural = [s for s, q in pairs if not is_brand_question(q)]
    branded = [s for s, q in pairs if is_brand_question(q)]
    return {"round": round_no, **_group_stats(natural, sc), "branded": _group_stats(branded, sc)}


def _group_stats(snaps: list[dict[str, Any]], sc: dict[Any, dict[str, Any]]) -> dict[str, Any]:
    totals, mentions, ranks = [], [], []
    by_question: dict[Any, list[bool]] = {}
    for s in snaps:
        score = sc.get(s["_id"])
        if score:
            totals.append(score["total_score"])
        mentioned = bool(s.get("mentions_brand"))
        mentions.append(mentioned)
        by_question.setdefault(s.get("question_id"), []).append(mentioned)
        if s.get("brand_rank") is not None:
            ranks.append(s["brand_rank"])

    answer_rate = rate_summary(sum(mentions), len(mentions))
    question_rate = rate_summary(sum(any(v) for v in by_question.values()), len(by_question))
    return {
        "n": len(snaps),
        "avg_total": round(sum(totals) / len(totals), 4) if totals else None,
        "mention_rate": answer_rate["rate"],
        "mention_k": answer_rate["k"], "mention_n": answer_rate["n"], "mention_ci": answer_rate["ci"],
        "question_mention_rate": question_rate["rate"],
        "question_mention_k": question_rate["k"],
        "question_mention_n": question_rate["n"],
        "question_mention_ci": question_rate["ci"],
        "avg_rank": round(sum(ranks) / len(ranks), 3) if ranks else None,
    }


def _comparison(cur: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        **comparison_status(base.get("mention_ci"), cur.get("mention_ci")),
        "base_mention_ci": base.get("mention_ci"),
        "cur_mention_ci": cur.get("mention_ci"),
        "question_change": comparison_status(
            base.get("question_mention_ci"), cur.get("question_mention_ci")
        ),
        "base_question_mention_ci": base.get("question_mention_ci"),
        "cur_question_mention_ci": cur.get("question_mention_ci"),
    }


def compare_rounds(version: str, platform: str, cur_round: int, base_round: int,
                   *, product_id: str, save: bool = True) -> dict[str, Any]:
    cur_pairs = _round_pairs(version, platform, cur_round, product_id)
    base_pairs = _round_pairs(version, platform, base_round, product_id)
    common = {s["question_id"] for s, _ in cur_pairs} & {s["question_id"] for s, _ in base_pairs}
    cur = _round_stats([p for p in cur_pairs if p[0]["question_id"] in common], cur_round, product_id)
    base = _round_stats([p for p in base_pairs if p[0]["question_id"] in common], base_round, product_id)

    def d(key: str):
        a, b = cur[key], base[key]
        return None if (a is None or b is None) else round(a - b, 4)

    natural_comparison = _comparison(cur, base)
    branded_comparison = _comparison(cur["branded"], base["branded"])
    comp = {
        "version": version, "platform": platform, "product_id": product_id,
        "base_round": base_round, "cur_round": cur_round,
        "rule_version": RULE_VERSION, "metric_scope": "non_brand_questions",
        "delta_total": d("avg_total"), "delta_mention": d("mention_rate"), "delta_rank": d("avg_rank"),
        # Backward-compatible top-level fields; use these for the interval decision, not delta alone.
        "change_status": natural_comparison["change_status"],
        "change_label": natural_comparison["change_label"],
        "base_mention_ci": natural_comparison["base_mention_ci"],
        "cur_mention_ci": natural_comparison["cur_mention_ci"],
        "natural_comparison": natural_comparison,
        "branded_comparison": branded_comparison,
        "common_questions": len(common),
        "base": base, "cur": cur, "created_at": datetime.now(timezone.utc),
    }
    if save:
        comp["comparison_id"] = f"cmp-{uuid.uuid4().hex[:8]}"
        col("retest_comparisons").insert_one(comp)
    return comp
