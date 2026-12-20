"""打分脚本：对未打分的 c_web 快照规则打分（可重跑、幂等）。

用法：python scripts/run_score.py [--version v1] [--platform doubao]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import col  # noqa: E402
from geo.scoring.engine import TraceabilityError, score_snapshot  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=None)
    ap.add_argument("--platform", default="doubao")
    args = ap.parse_args()

    query: dict = {"collect_path": "c_web", "scoring_eligible": True, "platform": args.platform,
                   "is_sample": {"$ne": True}}
    if args.version:
        query["question_set_version"] = args.version
    # 内容感知幂等：仅当快照比现有分数新（collected_at > computed_at）才重算
    scored_at = {s["snapshot_id"]: s.get("computed_at") for s in col("scores").find({"rule_version": "r1"})}

    done = skipped_trace = skipped_path = 0
    for snap in col("eval_snapshots").find(query):
        prev = scored_at.get(snap["_id"])
        if prev is not None and prev >= snap.get("collected_at"):
            continue
        try:
            sc = score_snapshot(snap)
            col("scores").update_one({"snapshot_id": snap["_id"], "rule_version": sc["rule_version"]},
                                     {"$set": sc}, upsert=True)
            done += 1
        except TraceabilityError as e:
            skipped_trace += 1
            print(f"[作废] {e}")
        except ValueError as e:
            skipped_path += 1
            print(f"[拒算] {e}")
    print(f"打分完成：新增 {done}，追溯作废 {skipped_trace}，路径拒算 {skipped_path}")


if __name__ == "__main__":
    main()