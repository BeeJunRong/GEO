"""AI 审事实：取要审的事实，存审的结果。怎么审见 evalset/ai_labeler.py 的 review_fact。"""
from __future__ import annotations

from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live, now


def to_review(product_id: str) -> list[dict[str, Any]]:
    """人还没审过、又找得到原文的事实。找不到原文的只能由人来审。"""
    out = []
    for f in col("brand_facts").find(live({"product_id": product_id, "reviewed.kind": {"$ne": "human"}})).sort("fact_id", 1):
        chunk = f.get("doc_id") and col("doc_chunks").find_one(live({"doc_id": f["doc_id"], "locator": f.get("locator")}))
        if chunk:
            out.append({"fact_id": f["fact_id"], "entity": f["entity"], "fact": f["fact"], "source": chunk["text"]})
    return out


def apply_review(product_id: str, results: list[dict[str, Any]], models: list[str]) -> dict[str, int]:
    """通过的记「AI 已审」；没通过的退回待确认，打分和写内容都不用它，等人来看。

    results: [{"fact_id", "fact", "keep"}]。审完以后内容又改过的、人已经审过的，不动。
    """
    done = {"kept": 0, "to_human": 0}
    for r in results:
        mine = {"product_id": product_id, "fact_id": r["fact_id"], "fact": r["fact"], "reviewed.kind": {"$ne": "human"}}
        mark = {"by": "、".join(models), "at": now(), "kind": "ai", "decision": "keep"}
        change = {"$set": {"confirmed": True, "reviewed": mark}} if r["keep"] else \
            {"$set": {"confirmed": False}, "$unset": {"reviewed": ""}}
        done["kept" if r["keep"] else "to_human"] += col("brand_facts").update_one(live(mine), change).matched_count
    audit("facts_ai_reviewed", target=product_id, detail={**done, "models": models})
    return done
