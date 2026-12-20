"""内容生成脚本（M3）。用法：
  单缺口：python scripts/generate_content.py --gap-id gap-xxxx
  全部：  python scripts/generate_content.py --all --version v1 --platform doubao
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.content.generator import generate_for_gap  # noqa: E402
from geo.db import col  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gap-id", default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--version", default="v1")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--entity", default="华为手机")
    args = ap.parse_args()

    if args.gap_id:
        print(generate_for_gap(args.gap_id, entity=args.entity))
        return
    if args.all:
        gaps = list(col("gap_reports").find({"question_set_version": args.version, "platform": args.platform}))
        done = {"approved": 0, "pending_fact": 0}
        for g in gaps:
            r = generate_for_gap(g["report_id"], entity=args.entity)
            done[r["status"]] = done.get(r["status"], 0) + 1
        print(f"生成完成: {done} / 共 {len(gaps)}")
        return
    ap.error("需 --gap-id 或 --all")


if __name__ == "__main__":
    main()