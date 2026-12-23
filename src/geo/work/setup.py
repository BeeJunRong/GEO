"""新品牌从零开始要做的几步，做没做从数据里看。docs/31 §3.4。"""
from __future__ import annotations

from typing import Any

from ..db import col
from ..facts.store import usable_facts
from ..utils.soft_delete import live

ENOUGH_FACTS = 10  # 少于这么多条，写稿和核对都不太够用（工程取舍）


def steps(product_id: str) -> list[dict[str, Any]]:
    """[{key, title, note, page, done}]，按该做的先后。page 是去做的页面。"""
    p = col("products").find_one(live({"product_id": product_id})) or {}
    mine = {"product_id": product_id}
    facts = len(usable_facts(product_id))
    waiting = col("brand_facts").count_documents(live({**mine, "confirmed": False}))
    frozen = col("questions").count_documents(live({**mine, "frozen": True}))
    drafts = col("questions").count_documents(live({**mine, "frozen": {"$ne": True}}))
    return [
        {"key": "brand", "title": "填品牌资料", "note": "品类、别的写法、说话的口气", "page": "brand",
         "done": p.get("category") not in (None, "", "其他")},
        {"key": "facts", "title": "放进产品资料", "page": "facts", "done": facts >= ENOUGH_FACTS,
         "note": f"已确认 {facts} 条，至少要 {ENOUGH_FACTS} 条" + (f"，还有 {waiting} 条等审核员确认" if waiting else "")},
        {"key": "questions", "title": "定下要问的问题", "page": "questions", "done": frozen > 0,
         "note": f"定稿了 {frozen} 个" + (f"，还有 {drafts} 个没定稿" if drafts else "")},
        {"key": "rivals", "title": "填竞品名单", "note": "用来看同样的问题 AI 选了谁", "page": "rivals", "done": bool(p.get("rivals"))},
        {"key": "collect", "title": "问一轮 AI", "note": "这是以后比较的起点", "page": "runs",
         "done": bool(col("eval_snapshots").find_one(live({**mine, "is_sample": {"$ne": True}})))},
        {"key": "report", "title": "出第一份报告", "note": "看现在是什么水平", "page": "reports",
         "done": bool(col("report_runs").find_one(live(mine)))},
    ]
