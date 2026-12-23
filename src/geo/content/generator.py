"""内容生成（M3）：围绕用户原问题写；缺问题或缺事实都不生成 + LLM 单次 + 有界重生成 + 待补事实队列。docs/08。"""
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


def _brand_name(product_id: str) -> str:
    """产品即品牌：品牌名取产品名；查不到返回空串，不用别的品牌顶替。"""
    return str((col("products").find_one({"product_id": product_id}) or {}).get("name") or "")


def _question_text(gap: dict) -> str:
    """缺口对应的用户原问题；优先同一产品、同一问句集版本。"""
    docs = [q for q in col("questions").find({"question_id": gap.get("question_id")})
            if q.get("product_id") in (gap.get("product_id"), None)]
    docs = [q for q in docs if q.get("question_set_version") == gap.get("question_set_version")] or docs
    return str(docs[0].get("text") or "").strip() if docs else ""


def _add_pending(gap: dict, entity: str, desc: str, product_id: str) -> None:
    col("pending_facts").insert_one({
        "pending_id": f"pf-{uuid.uuid4().hex[:8]}", "gap_id": gap["report_id"],
        "entity": entity, "missing_desc": desc[:300], "status": "pending",
        "product_id": product_id, "created_at": _now(),
    })


def generate_for_gap(gap_id: str, entity: str | None = None,
                     max_attempts: int = MAX_ATTEMPTS,
                     *, product_id: str) -> dict[str, Any]:
    gap = col("gap_reports").find_one({"report_id": gap_id}) or col("gap_reports").find_one({"_id": gap_id})
    if not gap:
        raise ValueError(f"gap not found: {gap_id}")
    entity = entity or _brand_name(product_id)
    question = _question_text(gap)
    base = {"draft_id": f"d-{uuid.uuid4().hex[:8]}", "gap_id": gap_id, "entity": entity,
            "question_id": gap.get("question_id"), "question_text": question,
            "product_id": product_id, "prompt_version": PROMPT_VERSION, "created_at": _now()}

    # 缺问题、缺品牌、缺事实都不生成（铁律）。只用原问题检索，不混入快照编号和缺口类型。
    ready = bool(question and entity)
    facts = retrieve(question, top_k=5, entity=entity, product_id=product_id) if ready else []
    if not facts:
        reason, why = (("no question", "缺口没有对应的问句，无法围绕问题生成") if not question
                       else ("no brand", f"产品 {product_id} 不存在或缺名称") if not entity
                       else ("no facts", "RAG 召回无支撑事实，待人工补录/确认"))
        _add_pending(gap, entity, why, product_id)
        col("content_drafts").insert_one({**base, "status": "pending_fact", "attempt": 0,
                                          "fact_check_status": "not_run", "absolutism_check": "not_run"})
        return {"status": "pending_fact", "draft_id": base["draft_id"], "reasons": [reason]}

    used = facts
    last_reasons: list[str] = []
    for attempt in range(1, max_attempts + 1):
        try:
            out = complete_json(SYSTEM, build_user(gap, used, question, entity))
        except LLMError as e:
            last_reasons = [f"LLM 调用失败: {e}"]
            continue
        if out.get("answerable") is False:  # 事实答不了这个问题：转人工补事实，不硬写
            last_reasons = [f"支撑事实不足以回答该问题: {out.get('missing') or '未说明'}"]
            break
        draft = {**base, "title": out.get("title"), "summary": out.get("summary"),
                 "body_paragraphs": out.get("body_paragraphs") or [],
                 "used_fact_ids": out.get("used_fact_ids") or [],
                 "source_urls": out.get("source_urls") or [], "attempt": attempt}
        ok, reasons = verify_draft(draft, used)
        draft["fact_check_status"] = "pass" if ok else "fail"
        draft["absolutism_check"] = "pass" if not any("绝对化" in r for r in reasons) else "fail"
        if ok:
            # Machines may pass fact checks, but publication still requires two human reviews.
            draft["status"] = "pending_review"
            draft["reviews"] = {
                "content": {"decision": "pending"},
                "fact": {"decision": "pending"},
            }
            col("content_drafts").insert_one(draft)
            return {"status": "pending_review", "draft_id": draft["draft_id"], "reasons": []}
        last_reasons = reasons

    # 仍不过 → 待补事实/人工，不产脏草稿
    _add_pending(gap, entity, "; ".join(last_reasons)[:300], product_id)
    col("content_drafts").insert_one({**base, "status": "pending_fact", "attempt": attempt,
                                      "fact_check_status": "fail", "absolutism_check": "fail",
                                      "last_reasons": last_reasons})
    return {"status": "pending_fact", "draft_id": base["draft_id"], "reasons": last_reasons}