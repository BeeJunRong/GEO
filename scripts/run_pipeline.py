"""固定工作流编排脚本。用法：
python scripts/run_pipeline.py --product 产品编号 --platform doubao [--no-collect] [--pdf] [--include-sample]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.collector.doubao import DEFAULT_REPEATS  # noqa: E402
from geo.jobs.store import JobError  # noqa: E402
from geo.pipeline.run import run_pipeline  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="formal")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--no-collect", action="store_true", help="跳过采集（仅打分+报表）")
    ap.add_argument("--no-score", action="store_true")
    ap.add_argument("--no-report", action="store_true")
    ap.add_argument("--round", type=int, default=None, help="不填：采集时新开一轮，不采集时用最新一轮")
    ap.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="每题问几次")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--pdf", action="store_true")
    ap.add_argument("--include-sample", action="store_true")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--brand", default=None, help="报表抬头，不填取产品名")
    args = ap.parse_args()

    try:
        summary = run_pipeline(
            version=args.version, platform=args.platform,
            do_collect=not args.no_collect, do_score=not args.no_score, do_report=not args.no_report,
            headless=args.headless, make_pdf=args.pdf, include_sample=args.include_sample, brand=args.brand,
            collect_round=args.round, repeats=args.repeats, product_id=args.product,
        )
    except JobError as exc:
        sys.exit(str(exc))
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()