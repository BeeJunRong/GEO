"""迁移（docs/19）：建默认公司/产品 + 为业务集合回填 product_id。幂等。"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import col  # noqa: E402

DEFAULT_PID = "p-huawei-phone"


def main() -> None:
    comps, prods = col("companies"), col("products")
    c = comps.find_one({"name": "华为公司"})
    if not c:
        c = {"company_id": f"c-{uuid.uuid4().hex[:8]}", "name": "华为公司",
             "created_at": datetime.now(timezone.utc)}
        comps.insert_one(c)
    cid = c["company_id"]
    p = prods.find_one({"product_id": DEFAULT_PID})
    if not p:
        p = {"product_id": DEFAULT_PID, "company_id": cid, "name": "华为手机",
             "category": "手机", "status": "active"}
        prods.insert_one(p)

    colls = ["questions", "brand_facts", "doc_chunks", "documents", "eval_snapshots",
             "scores", "gap_reports", "content_drafts", "pending_facts", "publish_records",
             "retest_comparisons", "report_runs"]
    for name in colls:
        r = col(name).update_many({"product_id": {"$exists": False}}, {"$set": {"product_id": DEFAULT_PID}})
        print(f"{name}: backfill {r.modified_count}")
    print("default product:", DEFAULT_PID)


if __name__ == "__main__":
    main()