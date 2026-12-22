"""打分脚本：对未打分的快照规则打分（可重跑、幂等）。

用法：python scripts/run_score.py [--version v1] [--platform doubao]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.collector.platforms import channel_of  # noqa: E402
from geo.db import col  # noqa: E402
from geo.scoring.engine import RULE_VERSION, TraceabilityError  # noqa: E402
from geo.scoring.persist import load_scoring_inputs, score_and_store  # noqa: E402
from geo.utils.snapshots import valid_snapshots  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=None)
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    args = ap.parse_args()

    query: dict = {"collect_path": channel_of(args.platform), "scoring_eligible": True, "platform": args.platform,
                   "is_sample": {"$ne": True}, "product_id": args.product}
    if args.version:
        query["question_set_version"] = args.version
    brand_word, fact_entries, brand_match = load_scoring_inputs(args.product)
    # 内容感知幂等：仅当快照比现有分数新（collected_at > computed_at）才重算
    scored_at = {s["snapshot_id"]: s.get("computed_at") for s in
                 col("scores").find({"rule_version": RULE_VERSION, "product_id": args.product})}

    done = skipped_trace = skipped_path = 0
    for snap, _ in valid_snapshots(query):
        prev = scored_at.get(snap["_id"])
        if prev is not None and prev >= snap.get("collected_at"):
            continue
        try:
            score_and_store(snap, brand_word, fact_entries, brand_match=brand_match)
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