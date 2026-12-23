"""M4 自检：对比上期 + 部署占位不算已发布 + 复测 wiring。不触发真实采集/真实部署。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.analysis.compare import compare_rounds  # noqa: E402
from geo.db import col  # noqa: E402
from geo.deploy.site import deploy_draft  # noqa: E402
from geo.scheduler.retest import run_retest  # noqa: E402

PID = "p-huawei-phone"  # 示例数据所属产品
DRAFT = "d-d42ee142"  # M3 端到端产出的草稿，要先在内容页通过两人审核


def main() -> None:
    ok = True
    c = compare_rounds("formal", "doubao", 1, 1, product_id=PID, save=False)
    print("[compare 1v1 delta_total=0]", c["delta_total"] == 0, c["delta_total"]); ok = ok and c["delta_total"] == 0

    before = col("publish_records").count_documents({})
    r = deploy_draft(DRAFT)
    same = col("publish_records").count_documents({}) == before
    print("[deploy 占位不登记]", r["published"], same); ok = ok and not r["published"] and same

    rr = run_retest("formal", "doubao", baseline="previous", do_collect=False, product_id=PID)
    print("[retest no-collect]", "base=", rr["base_round"], "cur=", rr["cur_round"], "delta=", rr["delta_total"])
    ok = ok and rr["cur_round"] >= 1

    print("\n==== M4 自检:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()