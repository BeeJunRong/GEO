"""采集脚本。先显示预估，输入 y 才开始；和网页发起的走同一张任务表、同一套限额。
豆包网页要登录。页面改版后抓不到回答时，用 --inspect 看新的页面结构（R-02）。

用法：
  单条（交互登录）：python scripts/run_collect.py --product 产品编号 --question q-0001
  批量：           python scripts/run_collect.py --product 产品编号
  官方 API：       python scripts/run_collect.py --product 产品编号 --platform deepseek_api
  不含品牌名的题： python scripts/run_collect.py --product 产品编号 --platform deepseek_api --scope no_brand
  无头（需已登录会话）：python scripts/run_collect.py --product 产品编号 --headless
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.collector.doubao import DEFAULT_REPEATS  # noqa: E402
from geo.collector.platforms import PLATFORMS  # noqa: E402
from geo.jobs.store import SCOPES, JobError  # noqa: E402
from geo.jobs.worker import collect_now  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="formal")
    ap.add_argument("--platform", default="doubao", choices=list(PLATFORMS))
    ap.add_argument("--product", default=None, help="产品编号 product_id（--inspect 时可不填）")
    ap.add_argument("--question", default=None, help="仅采集某 question_id")
    ap.add_argument("--scope", default="standard", choices=SCOPES,
                    help="standard 全部问题，no_brand 不含品牌名的问题，quick 每类随机抽 2 题")
    ap.add_argument("--round", type=int, default=None, help="不填：批量新开一轮，单题补进最新一轮")
    ap.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="批量采集时每题问几次（单题只问一次）")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--inspect", action="store_true", help="登录后 dump 真实 DOM 供校正选择器（R-02），会向豆包真实发送 1 条")
    args = ap.parse_args()

    if not args.inspect and not args.product:
        ap.error("采集需要 --product")

    try:
        if args.inspect:
            from geo.collector.doubao import inspect_dom
            inspect_dom(headless=args.headless)
            return
        results = collect_now(args.version, args.platform, scope=args.scope, collect_round=args.round,
                              headless=args.headless, repeats=1 if args.question else args.repeats,
                              only_question_id=args.question, product_id=args.product)
    except JobError as exc:
        print(exc)
        sys.exit(1)
    ok = sum(1 for r in results if r["ok"])
    print(f"\n采集完成：{ok}/{len(results)} 成功")


if __name__ == "__main__":
    main()