"""投放登记（M3）：记录渠道/URL/时间/负责人；不做自动发布（M4 或人工）。两人审核通过才能登记。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..content.review import check_publishable
from ..db import col
from ..utils.soft_delete import live


def register_publish(draft_id: str, channel: str, published_url: str, owner: str) -> dict[str, Any]:
    draft = col("content_drafts").find_one(live({"draft_id": draft_id}))
    if not draft:
        raise ValueError(f"草稿不存在或已删除：{draft_id}")
    check_publishable(draft)
    rec = {
        "record_id": f"pub-{uuid.uuid4().hex[:8]}",
        "draft_id": draft_id,
        "rev": draft.get("rev") or 1,  # 发出去的是第几版
        "product_id": draft.get("product_id"),  # B4 隔离：随草稿继承
        "channel": channel,
        "published_url": published_url,
        "published_at": datetime.now(timezone.utc),
        "owner": owner,
    }
    col("publish_records").insert_one(rec)
    rec.pop("_id", None)
    return rec