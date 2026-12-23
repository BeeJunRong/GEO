"""M4 自检：对比上期 + 部署幂等 + 复测 wiring。不触发真实采集/真实部署。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.analysis.compare import compare_rounds  # noqa: E402
from geo.db import col  # noqa: E402
from geo.deploy.site import deploy_draft  # noqa: E402
from geo.scheduler.retest import run_retest  # noqa: E402

PID = "p-huawei-phone"  # 示例数据所属产品
DRAFT = "d-verify-m4"  # 自包含的双审通过测试草稿


def main() -> None:
    ok = True
    col("content_drafts").update_one(
        {"draft_id": DRAFT},
        {"$set": {
            "product_id": PID, "status": "approved",
            "reviews": {"content": {"decision": "approved"}, "fact": {"decision": "approved"}},
        }},
        upsert=True,
    )
    c = compare_rounds("v1", "doubao", 1, 1, product_id=PID, save=False)
    print("[compare 1v1 delta_total=0]", c["delta_total"] == 0, c["delta_total"]); ok = ok and c["delta_total"] == 0

    r1 = deploy_draft(DRAFT)
    print("[deploy dryrun]", r1["channel"], r1["published_url"]); ok = ok and r1["channel"] == "dryrun"
    r2 = deploy_draft(DRAFT)
    print("[deploy 幂等]", r1["record_id"] == r2["record_id"]); ok = ok and r1["record_id"] == r2["record_id"]

    rr = run_retest("v1", "doubao", baseline="previous", do_collect=False, product_id=PID)
    print("[retest no-collect]", "base=", rr["base_round"], "cur=", rr["cur_round"], "delta=", rr["delta_total"])
    ok = ok and rr["cur_round"] >= 1

    col("publish_records").delete_many({"draft_id": DRAFT})  # 清理 verify 产物
    col("content_drafts").delete_many({"draft_id": DRAFT})
    print("\n==== M4 自检:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()