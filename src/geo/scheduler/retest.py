"""定时复测（M4）：采集新 round + 打分 + 对比上期。固定节点，非 Agent。docs/09 §2。

do_collect=True 需豆包登录（交互）；验证/无登录场景用 do_collect=False。
"""
from __future__ import annotations

from typing import Any

from ..analysis.compare import compare_rounds
from ..db import col
from ..scoring.engine import TraceabilityError, score_snapshot


def _rounds(version: str, platform: str) -> list[int]:
    return sorted({d["collect_round"] for d in col("eval_snapshots").find(
        {"question_set_version": version, "platform": platform}, {"collect_round": 1})})


def _score_round(version: str, platform: str, round_no: int) -> int:
    scored = {s["snapshot_id"] for s in col("scores").find({"rule_version": "r1"})}
    done = 0
    for s in col("eval_snapshots").find({
        "question_set_version": version, "platform": platform, "collect_round": round_no,
        "is_sample": {"$ne": True},
    }):
        if s["_id"] in scored:
            continue
        try:
            sc = score_snapshot(s)
            col("scores").update_one({"snapshot_id": s["_id"], "rule_version": sc["rule_version"]},
                                     {"$set": sc}, upsert=True)
            done += 1
        except (TraceabilityError, ValueError):
            pass
    return done


def run_retest(version: str = "v1", platform: str = "doubao",
               baseline: str = "previous", do_collect: bool = False,
               collect_round: int | None = None) -> dict[str, Any]:
    rounds = _rounds(version, platform)
    if do_collect:
        from ..collector.doubao import collect_batch
        nr = collect_round or (max(rounds) + 1 if rounds else 1)
        collect_batch(version, collect_round=nr, headless=False)  # 需登录
        rounds = _rounds(version, platform)
    if not rounds:
        raise ValueError("no collect rounds")
    cur = collect_round or rounds[-1]
    base = rounds[0] if baseline == "first" else (rounds[-2] if len(rounds) >= 2 else rounds[-1])
    _score_round(version, platform, cur)
    return compare_rounds(version, platform, cur, base)