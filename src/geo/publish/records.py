"""投放登记（M3）：记录渠道/URL/时间/负责人；不做自动发布（M4 或人工）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col


def register_publish(draft_id: str, channel: str, published_url: str, owner: str) -> dict[str, Any]:
    rec = {
        "record_id": f"pub-{uuid.uuid4().hex[:8]}",
        "draft_id": draft_id,
        "channel": channel,
        "published_url": published_url,
        "published_at": datetime.now(timezone.utc),
        "owner": owner,
    }
    col("publish_records").insert_one(rec)
    return rec