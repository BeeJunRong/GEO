"""定时复测脚本（M4）。用法：
  无采集对比：python scripts/run_retest.py --version v1 --platform doubao
  带采集(需登录)：python scripts/run_retest.py --version v1 --collect --round 2
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.scheduler.retest import run_retest  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v1")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--baseline", default="previous", choices=["previous", "first"])
    ap.add_argument("--collect", action="store_true", help="触发新 round 采集（需登录）")
    ap.add_argument("--round", type=int, default=None)
    args = ap.parse_args()
    result = run_retest(args.version, args.platform, baseline=args.baseline,
                        do_collect=args.collect, collect_round=args.round, product_id=args.product)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()