"""品牌事实录入脚本（M2）。用法：
python scripts/add_fact.py --entity 华为手机 --fact "..." --type price --url https://...
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.facts.store import add_fact  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--entity", required=True)
    ap.add_argument("--fact", required=True)
    ap.add_argument("--type", required=True, choices=["spec", "price", "feature", "claim"])
    ap.add_argument("--url", required=True)
    ap.add_argument("--mode", default="manual")
    args = ap.parse_args()
    doc = add_fact(args.entity, args.fact, args.type, args.url, input_mode=args.mode, product_id=args.product)
    print(f"fact_id={doc['fact_id']} conflict_flag={doc['conflict_flag']} entity={doc['entity']}")


if __name__ == "__main__":
    main()