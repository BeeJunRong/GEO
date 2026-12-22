"""r4 打分侧受控抽取（ADR-002 调用点 S1）：单次调用产出 品牌出现顺序 + 8 类事实点。

固定 prompt、单次、JSON 校验、原文子串校验；失败抛 LLMError 由 r4 走退化路径。
"""
from __future__ import annotations

from typing import Any

from ..llm.client import LLMError, complete_json
from .lexicon import ACC_CATEGORIES, is_channel_or_platform

_CATS = "、".join(ACC_CATEGORIES)

_SYSTEM = (
    "你是品牌可见度分析器。对给定 AI 回答做两件事，只输出 JSON：\n"
    '1. "brands": 按品牌在回答中**首次出现顺序**列出回答提及的所有品牌名（含中英文写法、竞品），'
    "每个必须是回答原文出现过的**连续子串**；不要输出渠道/平台/电商/应用商店名"
    "，也不要输出「不视为品牌」名单中的词。\n"
    '2. "facts": 抽取回答中关于目标品牌/其产品的事实点，每点含 category/claim/span 三个字段；'
    f"category 从 [{_CATS}] 中选一类；span 必须是回答原文逐字片段；"
    "泛泛科普句不算事实点；没有可抽点则 facts 为空数组。\n"
    "禁止编造：任何字段无法在原文定位就不输出。"
)


def extract_from_answer(answer: str, brand_word: str, aliases: list[str] | None = None,
                        competitors: list[str] | None = None,
                        exclude_words: list[str] | None = None) -> dict[str, Any]:
    """返回 {"brands": [..按出现顺序..], "facts": [{category,claim,span}]}；校验失败即剔除。

    产品配置（B3）：aliases=同族写法提示；competitors=监视名单提示；
    exclude_words=产品级剔除词（叠加在渠道/平台词表兜底之上）。
    """
    lines = [f"目标品牌：{brand_word}"]
    if aliases:
        lines.append(f"目标品牌其他写法（视为同一品牌）：{'、'.join(aliases)}")
    if competitors:
        lines.append(f"重点关注的竞品（若出现务必列入 brands）：{'、'.join(competitors)}")
    if exclude_words:
        lines.append(f"不视为品牌：{'、'.join(exclude_words)}")
    user = "\n".join(lines) + f"\n\n回答原文：\n{answer}"
    out = complete_json(_SYSTEM, user)
    if not isinstance(out, dict):
        raise LLMError("抽取输出非对象")
    return _validate(out, answer, exclude_words=exclude_words)


def _validate(out: dict[str, Any], answer: str,
              exclude_words: list[str] | None = None) -> dict[str, Any]:
    brands: list[str] = []
    excl = [w.lower() for w in (exclude_words or []) if w]
    for b in out.get("brands") or []:
        if not isinstance(b, str):
            continue
        b = b.strip()
        if not b or b not in answer or is_channel_or_platform(b):
            continue
        if any(w in b.lower() for w in excl):
            continue
        if b not in brands:
            brands.append(b)
    facts: list[dict[str, str]] = []
    for f in out.get("facts") or []:
        if not isinstance(f, dict):
            continue
        cat, claim, span = str(f.get("category", "")).strip(), str(f.get("claim", "")).strip(), str(f.get("span", "")).strip()
        if cat not in ACC_CATEGORIES or not span or span not in answer:
            continue
        facts.append({"category": cat, "claim": claim or span, "span": span})
    return {"brands": brands, "facts": facts}
