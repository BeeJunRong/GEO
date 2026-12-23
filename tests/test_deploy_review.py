"""部署适配器也必须执行双审门，不能只靠路由或前端。"""
from __future__ import annotations

import pytest

from geo.deploy.site import deploy_draft
from geo.db import col

PID = "p-deploy-review"
DRAFT = "d-deploy-review"


def test_deploy_requires_both_reviews() -> None:
    col("products").insert_one({"product_id": PID, "name": "部署品牌"})
    col("content_drafts").insert_one({
        "draft_id": DRAFT, "product_id": PID, "status": "pending_review",
        "reviews": {"content": {"decision": "approved"}, "fact": {"decision": "pending"}},
    })
    with pytest.raises(ValueError, match="both content and fact review"):
        deploy_draft(DRAFT)
    assert col("publish_records").count_documents({"draft_id": DRAFT}) == 0

    col("content_drafts").update_one({"draft_id": DRAFT}, {"$set": {
        "status": "approved", "reviews.fact.decision": "approved",
    }})
    record = deploy_draft(DRAFT)
    assert record["channel"] == "dryrun"
    assert col("publish_records").count_documents({"draft_id": DRAFT}) == 1
