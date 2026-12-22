"""问句集两版制迁移：v1→formal、v2→candidate（只动 questions 集合）。

eval_snapshots/scores 的 question_set_version 引用不动（历史快照保持原版本字符串）。
幂等：目标 (formal/candidate, question_id) 已存在时删除旧池副本而非改版本（防撞唯一索引）。
用法：python scripts/migrate_qset.py [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import col  # noqa: E402

MAP = {"v1": "formal", "v2": "candidate"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    qs = col("questions")
    for old, new in MAP.items():
        docs = list(qs.find({"question_set_version": old}))
        moved = dropped = 0
        for d in docs:
            if qs.find_one({"question_set_version": new, "question_id": d["question_id"]}):
                dropped += 1
                if not args.dry_run:
                    qs.delete_one({"_id": d["_id"]})
                continue
            moved += 1
            if not args.dry_run:
                qs.update_one({"_id": d["_id"]}, {"$set": {"question_set_version": new}})
        print(f"{old} → {new}: 改版本 {moved}，去重删除 {dropped}")

    from collections import Counter
    dist = Counter(d["question_set_version"] for d in qs.find({}, {"question_set_version": 1}))
    print("迁移后分布:", dict(dist), "| dry_run:", args.dry_run)


if __name__ == "__main__":
    main()
