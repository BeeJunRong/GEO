"""Web 触发采集入口（无 TTY 登录模式）。由后端 spawn。用法：
python scripts/run_collect_web.py --version v1 --round 1
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.collector.doubao import DEFAULT_REPEATS, collect_batch  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v1")
    ap.add_argument("--round", type=int, default=None, help="不填则新开一轮")
    ap.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="每题问几次")
    ap.add_argument("--scope", default="standard")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    args = ap.parse_args()
    collect_batch(args.version, collect_round=args.round, no_tty=True, scope=args.scope,
                  product_id=args.product, repeats=args.repeats)


if __name__ == "__main__":
    main()