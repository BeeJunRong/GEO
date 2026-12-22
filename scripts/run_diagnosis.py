"""缺口诊断脚本（M2）。用法：python scripts/run_diagnosis.py --product 产品编号 --platform doubao"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.diagnosis.engine import run_diagnosis  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="formal")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--entity", default=None, help="不填取产品名")
    args = ap.parse_args()
    result = run_diagnosis(args.version, args.platform, args.entity, product_id=args.product)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()