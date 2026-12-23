"""内容生成（M3）：围绕用户原问题写；缺问题或缺事实都不生成 + LLM 单次 + 有界重生成 + 待补事实队列。docs/08。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..rag.index import retrieve
from ..llm.client import complete_json_on_page as complete_json
from ..utils.product_match import own
from ..utils.soft_delete import live
from .prompt_v1 import PROMPT_VERSION, SYSTEM, build_user
from .redlines import tips
from .review import UNREVIEWED
from .verifier import verify_draft

MAX_ATTEMPTS = 2  # M3-R2 默认重生成上限
NO_RESULT = "模型没有写成，请再点一次；还是不行，就人工写。"


def _now():
    return datetime.now(timezone.utc)


def _brand_name(product_id: str) -> str:
    """产品即品牌：品牌名取产品名；查不到返回空串，不用别的品牌顶替。"""
    return str((col("products").find_one({"product_id": product_id}) or {}).get("name") or "")


def _question_text(gap: dict) -> str:
    """缺口对应的用户原问题；优先同一产品、同一问句集版本。"""
    docs = [q for q in col("questions").find(live({"question_id": gap.get("question_id")}))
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
    gap = col("gap_reports").find_one(live({"report_id": gap_id, "product_id": own(product_id)}))
    if not gap:
        raise ValueError("缺口不存在")
    entity = entity or _brand_name(product_id)
    question = _question_text(gap)
    base = {"draft_id": f"d-{uuid.uuid4().hex[:8]}", "gap_id": gap_id, "entity": entity,
            "question_id": gap.get("question_id"), "question_text": question,
            "product_id": product_id, "prompt_version": PROMPT_VERSION, "created_at": _now()}

    # 缺问题、缺品牌、缺事实都不生成（铁律）。只用原问题检索，不混入快照编号和缺口类型。
    ready = bool(question and entity)
    facts = retrieve(question, top_k=5, product_id=product_id) if ready else []
    if not facts:
        reason, why = (("no question", "找不到这个缺口对应的问题，没法围绕问题写") if not question
                       else ("no brand", f"产品 {product_id} 不存在或没有名称") if not entity
                       else ("no facts", "知识库里没有能回答这个问题的资料，请先补事实"))
        _add_pending(gap, entity, why, product_id)
        col("content_drafts").insert_one({**base, "status": "pending_fact", "attempt": 0,
                                          "fact_check_status": "not_run", "absolutism_check": "not_run",
                                          "last_reasons": [why]})
        return {"status": "pending_fact", "draft_id": base["draft_id"], "reasons": [reason], "message": why}

    used = facts
    last_reasons: list[str] = []  # 空的表示模型没写成：超时、报错或格式不对，和事实够不够没有关系
    for attempt in range(1, max_attempts + 1):
        try:
            out = complete_json(SYSTEM, build_user(gap, used, question, entity))
        except Exception as e:  # noqa: BLE001  # 超时、半截 JSON、格式不对都算没写成
            print(f"[generate] {gap_id}: {str(e)[:200]}")
            out = None
        if not isinstance(out, dict):
            last_reasons = []
            continue
        if out.get("answerable") is False:  # 事实答不了这个问题：转人工补事实，不硬写
            last_reasons = [f"现有事实答不了这个问题，还缺: {out.get('missing') or '未说明'}"]
            break
        title, summary, paras, ids = (out.get(k) for k in ("title", "summary", "body_paragraphs", "used_fact_ids"))
        if not (title and paras and ids and isinstance(paras, list) and isinstance(ids, list)
                and all(isinstance(x, str) for x in [title, summary or "", *paras, *ids])):
            last_reasons = []  # 空内容没有数字可查，不拦就会被当成通过
            continue
        draft = {**base, "title": title, "summary": summary, "body_paragraphs": paras, "used_fact_ids": ids,
                 "source_urls": out.get("source_urls") or [], "attempt": attempt}
        ok, reasons = verify_draft(draft, used)
        draft["fact_check_status"] = "pass" if ok else "fail"
        draft["absolutism_check"] = "pass" if not any("绝对化" in r for r in reasons) else "fail"
        if ok:
            draft.update(status="approved", **UNREVIEWED)
            draft["tips"] = tips("\n".join([title, summary or "", *paras]), used)
            col("content_drafts").insert_one(draft)
            return {"status": "approved", "draft_id": draft["draft_id"], "reasons": []}
        last_reasons = reasons

    if not last_reasons:
        return {"status": "advice", "reasons": [NO_RESULT]}
    # 仍不过 → 待补事实/人工，不产脏草稿
    _add_pending(gap, entity, "; ".join(last_reasons)[:300], product_id)
    col("content_drafts").insert_one({**base, "status": "pending_fact", "attempt": attempt,
                                      "fact_check_status": "fail", "absolutism_check": "fail",
                                      "last_reasons": last_reasons})
    return {"status": "pending_fact", "draft_id": base["draft_id"], "reasons": last_reasons}