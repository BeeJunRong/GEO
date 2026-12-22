"""知识库问答（带回溯）：召回 doc_chunks + 已确认 facts → 回答 + 来源。

优先 embedding 向量召回；BM25 保底；开启后改用混合检索（docs/15 §4.1）。无召回→"知识库无相关内容"（不编造）。
召回同时覆盖**手动事实**与**导入文档块**，避免"有事实却答暂无文档"。
"""
from __future__ import annotations

import re
from typing import Any

from ..config import get_settings
from ..db import col
from ..utils.soft_delete import live
from ..llm.client import LLMError, complete_json
from . import embed
from .hybrid import search_or_none
from .index import _bm25, _tokens

QA_SYSTEM = ("你是知识库问答助手。只依据提供的资料片段回答；片段无法支撑则回答'知识库无相关内容'。"
             "输出 JSON：{\"answer\": \"...\"}。")
# 流式用纯文本提示（避免前端显示原始 JSON）
QA_SYSTEM_TEXT = ("你是知识库问答助手。只依据提供的资料片段回答；片段无法支撑则回答'知识库无相关内容'。"
                  "直接用自然文本回答，不要输出 JSON、不要加引号或代码块。")
_GREET = re.compile(r"你好|您好|hi\b|hello|你是什么|你是谁|你能做什么|帮助|help|在吗", re.I)
CHITCHAT_ANSWER = ("我是 GEO 知识库助手。我可以回答知识库内**导入文档**与**已确认事实**的问题，并给出来源回溯。"
                   "请直接提问，例如：'这款产品的价格是多少'。")


def _collect_items(product_id: str) -> list[tuple[str, dict]]:
    """合并召回源：导入文档块 + 已确认事实（按 product_id 隔离）。返回 [(text, source)]。"""
    items: list[tuple[str, dict]] = []
    docs = {d["doc_id"]: d for d in col("documents").find(live({}))}
    for c in col("doc_chunks").find(live({"product_id": product_id})):
        items.append((c["text"], {"doc_id": c["doc_id"],
                                  "filename": docs.get(c["doc_id"], {}).get("filename"),
                                  "locator": c["locator"], "excerpt": c["text"][:200]}))
    for f in col("brand_facts").find(live({"confirmed": {"$ne": False}, "product_id": product_id})):
        items.append((f["fact"], {"doc_id": None, "filename": "事实条目",
                                  "locator": f["fact_id"], "excerpt": f["fact"][:200],
                                  "source_url": f.get("source_url")}))
    return items


def rank_current(question: str, texts: list[str], top_k: int) -> list[tuple[float, int]]:
    """现在的排法：先用向量，向量用不了或没命中再用关键词。返回 [(分数, 第几条)]。"""
    try:
        vecs = embed.encode([question, *texts])
        sims = (vecs[1:] @ vecs[0]).tolist()
        hits = [(s, i) for i, s in enumerate(sims) if s >= 0.35]
    except Exception:  # noqa: BLE001
        hits = []
    if not hits:  # BM25 保底
        scores = _bm25(_tokens(question), [_tokens(t) for t in texts])
        hits = [(s, i) for i, s in enumerate(scores) if s >= 1.0]
    return sorted(hits, key=lambda x: -x[0])[:top_k]


def recall(question: str, top_k: int = 5, *, product_id: str) -> tuple[list, list[dict], str]:
    """召回 → (hits=[(score,text,source)], sources, extractive)。无召回返回空 sources。"""
    items = _collect_items(product_id)
    if not items:
        return [], [], (CHITCHAT_ANSWER if _GREET.search(question) else "知识库无相关内容（暂无导入文档与事实）")
    texts = [t[:500] for t, _ in items]
    ranked = search_or_none(question, texts, top_k)
    if ranked is None:
        ranked = rank_current(question, texts, top_k)
    hits = [(s, texts[i], items[i][1]) for s, i in ranked]
    if not hits:
        return [], [], (CHITCHAT_ANSWER if _GREET.search(question) else "知识库无相关内容")
    sources = [src for _s, _t, src in hits]
    extractive = "\n\n".join(t[:300] for _s, t, _src in hits)
    return hits, sources, extractive


def _build_user(question: str, hits: list) -> str:
    parts = [f"问题：{question}", "资料片段："]
    for i, (_s, t, src) in enumerate(hits, 1):
        parts.append(f"[{i}] (locator={src['locator']}) {t[:400]}")
    return "\n".join(parts)


def answer_question(question: str, entity: str | None = None, top_k: int = 5,
                    *, product_id: str) -> dict[str, Any]:
    hits, sources, extractive = recall(question, top_k, product_id=product_id)
    mode = get_settings().qa_mode
    answer = extractive
    if mode == "generative" and hits:
        try:
            out = complete_json(QA_SYSTEM, _build_user(question, hits))
            if out.get("answer"):
                answer = out["answer"]
        except LLMError:
            pass
    if "无相关内容" in answer:
        sources = []
    return {"answer": answer, "sources": sources, "mode": mode}