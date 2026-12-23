"""复测脚本（M4），由人运行。用法：
  只对比：python scripts/run_retest.py --product 产品编号 --platform doubao
  先采一轮再对比（豆包要登录）：python scripts/run_retest.py --product 产品编号 --platform doubao --collect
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
    ap.add_argument("--version", default="formal")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--baseline", default="previous", choices=["previous", "first"])
    ap.add_argument("--collect", action="store_true", help="先采新的一轮再对比，会先打印预估、等你确认")
    ap.add_argument("--round", type=int, default=None)
    args = ap.parse_args()
    try:
        result = run_retest(args.version, args.platform, baseline=args.baseline,
                            do_collect=args.collect, collect_round=args.round, product_id=args.product)
    except ValueError as exc:
        sys.exit(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
