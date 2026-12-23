"""生成报表脚本。用法：
python scripts/generate_report.py --product 产品编号 --platform doubao --lang zh [--include-sample] [--pdf]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.report.generator import generate_report  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="formal")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--lang", default="zh", choices=["zh", "en"])
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--brand", default=None, help="报表抬头，不填取产品名")
    ap.add_argument("--round", type=int, default=None, help="采集轮次，不填取最新一轮")
    ap.add_argument("--include-sample", action="store_true", help="包含示例数据（演示用，带水印）")
    ap.add_argument("--pdf", action="store_true", help="尝试转 PDF（需 playwright chromium，未验证）")
    args = ap.parse_args()

    result = generate_report(
        question_set_version=args.version,
        platform=args.platform,
        language=args.lang,
        brand_name=args.brand,
        include_sample=args.include_sample,
        make_pdf=args.pdf,
        collect_round=args.round,
        product_id=args.product,
    )
    print("报表生成结果:")
    for k, v in result.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()