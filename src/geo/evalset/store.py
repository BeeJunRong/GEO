"""评测集的存取。"""
from __future__ import annotations

from typing import Any

from ..db import col
from ..utils.soft_delete import live


def save_items(items: list[dict[str, Any]]) -> int:
    """存题目，已有的不动。返回新增条数。"""
    have = {d["item_id"] for d in col("gold_items").find(
        live({"item_id": {"$in": [i["item_id"] for i in items]}}), {"item_id": 1})}
    new = [dict(i) for i in items if i["item_id"] not in have]
    if new:
        col("gold_items").insert_many(new)
    return len(new)
