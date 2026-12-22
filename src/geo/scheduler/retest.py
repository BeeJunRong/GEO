"""定时复测（M4）：采集新 round + 打分 + 对比上期。固定节点，非 Agent。docs/09 §2。

do_collect=True 需豆包登录（交互）；验证/无登录场景用 do_collect=False。
"""
from __future__ import annotations

from typing import Any

from ..analysis.compare import compare_rounds
from ..db import col
from ..facts.versions import fact_marks
from ..scoring.engine import RULE_VERSION, TraceabilityError
from ..scoring.persist import load_scoring_inputs, needs_scoring, score_and_store, scoring_key
from ..utils.snapshots import round_filter, valid_snapshots


def _rounds(version: str, platform: str, product_id: str) -> list[int]:
    return sorted({d.get("collect_round") or 1 for d in col("eval_snapshots").find(
        {"question_set_version": version, "platform": platform, "product_id": product_id},
        {"collect_round": 1})})


def _score_round(version: str, platform: str, round_no: int, product_id: str) -> int:
    brand_word, fact_entries, brand_match = load_scoring_inputs(product_id)
    key, marks = scoring_key(brand_word, brand_match), fact_marks(fact_entries)
    scored = {s["snapshot_id"]: s for s in
              col("scores").find({"rule_version": RULE_VERSION, "product_id": product_id})}
    done = 0
    for s, _ in valid_snapshots({
        "question_set_version": version, "platform": platform, "collect_round": round_filter(round_no),
        "is_sample": {"$ne": True}, "product_id": product_id,
    }):
        if not needs_scoring(s, scored.get(s["_id"]), key, marks):
            continue
        try:
            score_and_store(s, brand_word, fact_entries, brand_match=brand_match)
            done += 1
        except (TraceabilityError, ValueError):
            pass
    return done


def run_retest(version: str = "formal", platform: str = "doubao",
               baseline: str = "previous", do_collect: bool = False,
               collect_round: int | None = None,
               *, product_id: str) -> dict[str, Any]:
    rounds = _rounds(version, platform, product_id)
    if do_collect:
        from ..collector.doubao import collect_batch
        nr = collect_round or (max(rounds) + 1 if rounds else 1)
        collect_batch(version, collect_round=nr, headless=False, product_id=product_id)  # 需登录
        rounds = _rounds(version, platform, product_id)
    if not rounds:
        raise ValueError("还没有采集数据，不能复测对比")
    cur = collect_round or rounds[-1]
    base = rounds[0] if baseline == "first" else (rounds[-2] if len(rounds) >= 2 else rounds[-1])
    for r in {base, cur}:  # 基线轮也补打：规则升版后旧分数不消费，否则对比缺基线
        _score_round(version, platform, r, product_id)
    return compare_rounds(version, platform, cur, base, product_id=product_id)