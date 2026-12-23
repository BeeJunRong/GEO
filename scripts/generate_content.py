"""内容生成脚本（M3）。用法：
  单缺口：python scripts/generate_content.py --product 产品编号 --gap-id gap-xxxx
  最近一次诊断的全部缺口：python scripts/generate_content.py --product 产品编号 --all --platform doubao
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.content.formats import FORMATS  # noqa: E402
from geo.content.generator import generate_for_gap  # noqa: E402
from geo.jobs.store import ensure_indexes  # noqa: E402
from geo.db import col  # noqa: E402
from geo.utils.soft_delete import live  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gap-id", default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--version", default="formal")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--entity", default=None, help="品牌名，不填取产品名")
    ap.add_argument("--format", default="qa", choices=list(FORMATS), help="稿型：" + "、".join(f"{k} {f.label}" for k, f in FORMATS.items()))
    ap.add_argument("--site", default="", help="要发的网站编号，可以不填")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    args = ap.parse_args()
    ensure_indexes()

    if args.gap_id:
        print(generate_for_gap(args.gap_id, args.format, args.site, args.entity, product_id=args.product))
        return
    if args.all:
        scope = {"question_set_version": args.version, "platform": args.platform, "product_id": args.product}
        last = col("diagnose_runs").find_one(live({**scope, "status": "finished"}), sort=[("diagnose_number", -1)]) or {}
        gaps = list(col("gap_reports").find(live({**scope, "diagnose_number": last.get("diagnose_number")})))
        done = {"approved": 0, "pending_fact": 0, "failed": 0}
        for g in gaps:
            r = generate_for_gap(g["report_id"], args.format, args.site, args.entity, product_id=args.product)
            done[r["status"]] = done.get(r["status"], 0) + 1
        print(f"生成完成: {done} / 共 {len(gaps)}")
        return
    ap.error("需 --gap-id 或 --all")


if __name__ == "__main__":
    main()