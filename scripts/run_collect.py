"""采集脚本（豆包）。⚠️ 未验证：需真实登录 + 选择器实测（R-01/R-02）。

用法：
  单条（交互登录）：python scripts/run_collect.py --question q-0001 --version v1
  批量：           python scripts/run_collect.py --version v1
  无头（需已登录会话）：python scripts/run_collect.py --version v1 --headless
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.collector.doubao import DEFAULT_REPEATS, collect_batch, collect_one  # noqa: E402
from geo.db import col  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v1")
    ap.add_argument("--product", default=None, help="产品编号 product_id（--inspect 时可不填）")
    ap.add_argument("--question", default=None, help="仅采集某 question_id")
    ap.add_argument("--round", type=int, default=None, help="不填：批量新开一轮，单题补进最新一轮")
    ap.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="批量采集时每题问几次")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--inspect", action="store_true", help="登录后 dump 真实 DOM 供校正选择器（R-02）")
    args = ap.parse_args()

    if args.inspect:
        from geo.collector.doubao import inspect_dom
        inspect_dom(headless=args.headless)
        return
    if not args.product:
        ap.error("采集需要 --product")

    if args.question:
        q = col("questions").find_one({"question_set_version": args.version, "question_id": args.question,
                                      "product_id": args.product, "deleted_at": None})
        if not q:
            print(f"未找到问句 {args.question}")
            sys.exit(1)
        snap = collect_one(q["text"], q["question_id"], args.version,
                           collect_round=args.round, headless=args.headless, product_id=args.product)
        print(f"采集完成 snapshot_id={snap['_id']} mentions={snap['mentions_brand']} rank={snap['brand_rank']}")
    else:
        results = collect_batch(args.version, collect_round=args.round, headless=args.headless,
                                repeats=args.repeats, product_id=args.product)
        ok = sum(1 for r in results if r["ok"])
        print(f"\n采集完成：{ok}/{len(results)} 成功")


if __name__ == "__main__":
    main()