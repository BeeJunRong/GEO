"""AI 摘事实、审事实：取要处理的，存结果。怎么摘怎么审见 evalset/ai_labeler.py。"""
from __future__ import annotations

from typing import Any

from ..db import col
from ..utils.product_match import product_name
from ..utils.soft_delete import audit, live, now
from .store import add_fact, confirm_facts


def to_review(product_id: str) -> list[dict[str, Any]]:
    """人还没审过、又找得到原文的事实。找不到原文的只能由人来审。"""
    out = []
    for f in col("brand_facts").find(live({"product_id": product_id, "reviewed.kind": {"$ne": "human"}})).sort("fact_id", 1):
        chunk = f.get("doc_id") and col("doc_chunks").find_one(live({"doc_id": f["doc_id"], "locator": f.get("locator")}))
        if chunk:
            out.append({"fact_id": f["fact_id"], "entity": f["entity"], "fact": f["fact"], "source": chunk["text"]})
    return out


def to_extract(product_id: str) -> list[dict[str, Any]]:
    """导入过的资料，一段一条。"""
    entity = product_name(product_id)
    return [{"chunk_id": c["chunk_id"], "entity": entity, "text": c["text"]}
            for c in col("doc_chunks").find(live({"product_id": product_id})).sort("chunk_id", 1)]


def _mark(models: list[str]) -> dict[str, Any]:
    return {"by": "、".join(models), "at": now(), "kind": "ai", "decision": "keep"}


def save_extracted(product_id: str, rows: list[dict[str, Any]], models: list[str]) -> dict[str, int]:
    """存摘出来的事实。两个模型都通过的可以直接用，没通过的待人确认。rows: [{"chunk_id", "facts": [...]}]。"""
    done = {"kept": 0, "to_human": 0}
    docs = {d["doc_id"]: d["filename"] for d in col("documents").find(live({"product_id": product_id}))}
    entity = product_name(product_id)
    for row in rows:
        chunk = col("doc_chunks").find_one(live({"product_id": product_id, "chunk_id": row["chunk_id"]}))
        for f in row["facts"] if chunk else []:
            old = col("brand_facts").find_one(live({"fact": f["fact"], "product_id": product_id}))
            if old:  # 别的段落里已经摘过同一句
                continue
            doc = add_fact(entity, f["fact"], f["fact_type"], f"doc://{docs.get(chunk['doc_id'], '')}#{chunk['locator']}",
                           "ai_extract", product_id=product_id)
            col("brand_facts").update_one({"fact_id": doc["fact_id"]}, {"$set": {
                "source_type": "doc", "doc_id": chunk["doc_id"], "locator": chunk["locator"], "quote": f["quote"],
                "confirmed": f["keep"], **({"reviewed": _mark(models)} if f["keep"] else {})}})
            done["kept" if f["keep"] else "to_human"] += 1
    audit("facts_ai_extracted", target=product_id, detail={**done, "models": models})
    return done


def apply_review(product_id: str, results: list[dict[str, Any]], models: list[str]) -> dict[str, int]:
    """通过的记「AI 已审」；没通过的退回待确认，打分和写内容都不用它，等人来看。

    results: [{"fact_id", "fact", "keep"}]。审完以后内容又改过的、人已经审过的，不动。
    """
    done, kept = {"kept": 0, "to_human": 0}, []
    for r in results:
        mine = live({"product_id": product_id, "fact_id": r["fact_id"], "fact": r["fact"], "reviewed.kind": {"$ne": "human"}})
        if r["keep"]:
            kept += col("brand_facts").find(mine)
        else:
            done["to_human"] += col("brand_facts").update_one(
                mine, {"$set": {"confirmed": False}, "$unset": {"reviewed": ""}}).matched_count
    done["kept"] = confirm_facts(product_id, kept, reviewed=_mark(models))
    audit("facts_ai_reviewed", target=product_id, detail={**done, "models": models})
    return done
