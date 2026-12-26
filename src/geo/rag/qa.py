"""知识库问答（带回溯）：召回 doc_chunks + 能用的 facts → 回答 + 来源。

检索见 index.py 的 rank。无召回→"知识库无相关内容"（不编造）。
召回同时覆盖**手动事实**与**导入文档块**，避免"有事实却答暂无文档"。
"""
from __future__ import annotations

import re
from typing import Any

from ..config import get_settings
from ..db import col
from ..facts.store import usable_facts
from ..utils.soft_delete import live
from ..llm import usage
from ..llm.client import LLMError, complete_json
from .index import rank

QA_SYSTEM = ("你是知识库问答助手。只依据提供的资料片段回答；片段无法支撑则回答'知识库无相关内容'。"
             "输出 JSON：{\"answer\": \"...\"}。")
# 流式用纯文本提示（避免前端显示原始 JSON）
QA_SYSTEM_TEXT = ("你是知识库问答助手。只依据提供的资料片段回答；片段无法支撑则回答'知识库无相关内容'。"
                  "直接用自然文本回答，不要输出 JSON、不要加引号或代码块。")
SHOWN = 300  # 直接给原文时，每条最多显示多少字
_GREET = re.compile(r"你好|您好|hi\b|hello|你是什么|你是谁|你能做什么|帮助|help|在吗", re.I)
CHITCHAT_ANSWER = ("我是 GEO 知识库助手。我可以回答知识库内**导入文档**与**已确认事实**的问题，并给出来源回溯。"
                   "请直接提问，例如：'这款产品的价格是多少'。")


def _collect_items(product_id: str) -> list[tuple[str, dict]]:
    """合并召回源：导入文档块 + 能用的事实（按 product_id 隔离）。返回 [(text, source)]。"""
    items: list[tuple[str, dict]] = []
    docs = {d["doc_id"]: d for d in col("documents").find(live({}))}
    for c in col("doc_chunks").find(live({"product_id": product_id})):
        items.append((c["text"], {"doc_id": c["doc_id"],
                                  "filename": docs.get(c["doc_id"], {}).get("filename"),
                                  "locator": c["locator"], "excerpt": c["text"][:200]}))
    for f in usable_facts(product_id):
        items.append((f["fact"], {"doc_id": None, "filename": "事实条目",
                                  "locator": f["fact_id"], "excerpt": f["fact"][:200],
                                  "source_url": f.get("source_url")}))
    return items


def _no_repeats(hits: list[tuple[float, str, dict]]) -> list[tuple[float, str, dict]]:
    """资料里的一句话确认成事实后两边都搜得到，只留长的那条，位置按靠前的算。"""
    kept: list[tuple[float, str, dict]] = []
    for hit in hits:
        mine = re.sub(r"\W", "", hit[1][:SHOWN])
        same = [i for i, k in enumerate(kept) if mine in (other := re.sub(r"\W", "", k[1][:SHOWN])) or other in mine]
        if not same:
            kept.append(hit)
        elif len(mine) > len(re.sub(r"\W", "", kept[same[0]][1][:SHOWN])):
            kept[same[0]] = (kept[same[0]][0], *hit[1:])
            kept = [k for i, k in enumerate(kept) if i not in same[1:]]
    return kept


def recall(question: str, top_k: int = 5, *, product_id: str) -> tuple[list, list[dict], str]:
    """召回 → (hits=[(score,text,source)], sources, extractive)。无召回返回空 sources。"""
    items = _collect_items(product_id)
    if not items:
        return [], [], (CHITCHAT_ANSWER if _GREET.search(question) else "知识库无相关内容（暂无导入文档与事实）")
    texts = [t[:500] for t, _ in items]
    hits = _no_repeats([(s, texts[i], items[i][1]) for s, i in rank(question, texts, top_k * 2)])[:top_k]
    if not hits:
        return [], [], (CHITCHAT_ANSWER if _GREET.search(question) else "知识库无相关内容")
    sources = [src for _s, _t, src in hits]
    extractive = "\n\n".join(t[:SHOWN] for _s, t, _src in hits)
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
            with usage.about("ask", product_id):
                out = complete_json(QA_SYSTEM, _build_user(question, hits))
            if out.get("answer"):
                answer = out["answer"]
        except LLMError:
            pass
    if "无相关内容" in answer:
        sources = []
    return {"answer": answer, "sources": sources, "mode": mode}