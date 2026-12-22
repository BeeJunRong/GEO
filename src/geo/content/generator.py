"""内容生成（M3）：缺事实不生成 + LLM 单次 + 有界重生成 + 待补事实队列。docs/08。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..rag.index import retrieve
from ..llm.client import LLMError, complete_json
from .prompt_v1 import PROMPT_VERSION, SYSTEM, build_user
from .verifier import verify_draft

MAX_ATTEMPTS = 2  # M3-R2 默认重生成上限


def _now():
    return datetime.now(timezone.utc)


def _add_pending(gap: dict, entity: str, desc: str, product_id: str) -> None:
    col("pending_facts").insert_one({
        "pending_id": f"pf-{uuid.uuid4().hex[:8]}", "gap_id": gap["report_id"],
        "entity": entity, "missing_desc": desc[:300], "status": "pending",
        "product_id": product_id, "created_at": _now(),
    })


def generate_for_gap(gap_id: str, entity: str = "华为手机",
                     max_attempts: int = MAX_ATTEMPTS,
                     product_id: str = "p-huawei-phone") -> dict[str, Any]:
    gap = col("gap_reports").find_one({"report_id": gap_id}) or col("gap_reports").find_one({"_id": gap_id})
    if not gap:
        raise ValueError(f"gap not found: {gap_id}")
    query = f"{gap.get('question_id', '')} {gap.get('evidence', '')} {gap.get('gap_type', '')}"
    facts = retrieve(query, top_k=5, entity=entity, product_id=product_id)
    base = {"draft_id": f"d-{uuid.uuid4().hex[:8]}", "gap_id": gap_id, "entity": entity,
            "product_id": product_id, "prompt_version": PROMPT_VERSION, "created_at": _now()}

    # 缺事实不生成（铁律）
    if not facts:
        _add_pending(gap, entity, "RAG 召回无支撑事实，待人工补录/确认", product_id)
        col("content_drafts").insert_one({**base, "status": "pending_fact", "attempt": 0,
                                          "fact_check_status": "not_run", "absolutism_check": "not_run"})
        return {"status": "pending_fact", "draft_id": base["draft_id"], "reasons": ["no facts"]}

    used = facts
    last_reasons: list[str] = []
    for attempt in range(1, max_attempts + 1):
        try:
            out = complete_json(SYSTEM, build_user(gap, used))
        except LLMError as e:
            last_reasons = [f"LLM 调用失败: {e}"]
            continue
        draft = {**base, "title": out.get("title"), "summary": out.get("summary"),
                 "body_paragraphs": out.get("body_paragraphs") or [],
                 "used_fact_ids": out.get("used_fact_ids") or [],
                 "source_urls": out.get("source_urls") or [], "attempt": attempt}
        ok, reasons = verify_draft(draft, used)
        draft["fact_check_status"] = "pass" if ok else "fail"
        draft["absolutism_check"] = "pass" if not any("绝对化" in r for r in reasons) else "fail"
        if ok:
            draft["status"] = "approved"
            col("content_drafts").insert_one(draft)
            return {"status": "approved", "draft_id": draft["draft_id"], "reasons": []}
        last_reasons = reasons

    # 仍不过 → 待补事实/人工，不产脏草稿
    _add_pending(gap, entity, "; ".join(last_reasons)[:300], product_id)
    col("content_drafts").insert_one({**base, "status": "pending_fact", "attempt": max_attempts,
                                      "fact_check_status": "fail", "absolutism_check": "fail",
                                      "last_reasons": last_reasons})
    return {"status": "pending_fact", "draft_id": base["draft_id"], "reasons": last_reasons}