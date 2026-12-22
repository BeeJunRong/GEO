"""r4 打分侧受控抽取（ADR-002 调用点 S1）：单次调用产出 品牌出现顺序 + 8 类事实点。

固定 prompt、单次、JSON 校验、原文子串校验；失败抛 LLMError，由 r4 记为「没测到」。
"""
from __future__ import annotations

import re
from typing import Any

from ..evalset.ai_labeler import locate
from ..llm import client as llm_client
from ..llm.client import LLMError
from .lexicon import ACC_CATEGORIES, is_channel_or_platform
from .quantities import normalize

# 只给类别名时模型漏得多，所以每类写清包含什么
_CATEGORY_HELP = {
    "价格区间": "售价、优惠、收费标准",
    "主营产品线": "有哪些产品和型号，产品的规格参数、功能、技术和工艺；公司做什么、属于哪个集团、在哪里、有没有工厂、得过什么奖项和认证",
    "成立年份": "品牌成立、产品上市的时间",
    "交期": "发货、交付要多久",
    "服务网点": "门店、专柜、维修点",
    "成分": "含有或不含什么、含量多少",
    "功效宣称": "能解决什么问题，适合哪些人",
    "渠道": "在哪里能买到",
}

_SYSTEM = (
    "你是品牌可见度分析器。对给定 AI 回答做两件事，只输出 JSON：\n"
    '1. "brands": 按品牌在回答中**首次出现顺序**列出回答提及的所有品牌名（含中英文写法、竞品），'
    "每个必须是回答原文出现过的**连续子串**；不要输出渠道/平台/电商/应用商店名"
    "，也不要输出「不视为品牌」名单中的词。\n"
    '2. "facts": 把回答里关于目标品牌和它的产品、能查证真假的说法逐条列全，每条含 category/claim/span 三个字段。\n'
    "从头到尾逐句看，列表和表格的每一项也要看；一句话里有几件事就分成几条。category 选一类：\n"
    + "".join(f"- {c}：{_CATEGORY_HELP[c]}\n" for c in ACC_CATEGORIES) +
    "不要列：好用、口碑好这类评价，一般科普，建议，说别的品牌的话。\n"
    "span 必须是回答原文逐字片段，只截说这件事的那一小段；"
    "claim 是一句单独拿出来也看得懂的话，写明是哪个品牌的哪个产品（「它」「这款」换成具体名字），不改动数字；"
    "没有可列的则 facts 为空数组。\n"
    "禁止编造：任何字段无法在原文定位就不输出。"
)


def ask_json(system: str, user: str, temperature: float = 0.2) -> dict[str, Any]:
    """打分侧统一的模型入口。超时、半截 JSON、缺字段都抛 LLMError，调用方只需要处理这一种失败。"""
    try:
        out = llm_client.complete_json(system, user, temperature=temperature)
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError(f"模型返回的格式不对：{str(e)[:100]}") from e
    if not isinstance(out, dict):
        raise LLMError("模型返回的不是 JSON 对象")
    return out


def extract_from_answer(answer: str, brand_word: str, aliases: list[str] | None = None,
                        exclude_words: list[str] | None = None) -> dict[str, Any]:
    """返回 {"brands": [..按出现顺序..], "facts": [{category,claim,span}]}；校验失败即剔除。
    模型没给事实那一半，或者给了却一条都用不了时，facts 是 None，表示没测到。

    产品配置（B3）：aliases=同族写法提示；exclude_words=产品级剔除词（叠加在渠道/平台词表兜底之上）。
    其它品牌不设监视名单，完全由 LLM 从回答原文抽取。
    """
    lines = [f"目标品牌：{brand_word}"]
    if aliases:
        lines.append(f"目标品牌其他写法（视为同一品牌）：{'、'.join(aliases)}")
    if exclude_words:
        lines.append(f"不视为品牌：{'、'.join(exclude_words)}")
    user = "\n".join(lines) + f"\n\n回答原文：\n{answer}"
    return _validate(ask_json(_SYSTEM, user), answer, exclude_words=exclude_words)


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def same_numbers(text: str, answer: str) -> bool:
    """改写出来的话里，数字都要在回答里出现过。"""
    def digits(s: str) -> set[str]:
        return set(re.findall(r"\d+(?:\.\d+)?", normalize(s)))
    return digits(text) <= digits(answer)


def valid_facts(items: Any, answer: str) -> list[dict[str, str]]:
    """只留类别对、原文里找得到的事实点。改写时多出数字的，换回原文那一段。

    模型抄片段时常丢掉空格、** 和 |，所以比对时不看这些，找到后 span 换成原文那一段。
    """
    facts: list[dict[str, str]] = []
    for f in _as_list(items):
        if not isinstance(f, dict):
            continue
        cat, claim, span = (str(f.get(k) or "").strip() for k in ("category", "claim", "span"))
        at = locate(answer, span)
        if cat not in ACC_CATEGORIES or not at:
            continue
        span = answer[at[0]:at[1]]
        if not claim or not same_numbers(claim, answer):
            claim = span
        fact = {"category": cat, "claim": claim, "span": span}
        if fact not in facts:
            facts.append(fact)
    return facts


def _validate(out: dict[str, Any], answer: str,
              exclude_words: list[str] | None = None) -> dict[str, Any]:
    brands: list[str] = []
    excl = [w.lower() for w in (exclude_words or []) if w]
    for b in _as_list(out.get("brands")):
        if not isinstance(b, str):
            continue
        b = b.strip()
        if not b or b not in answer or is_channel_or_platform(b):
            continue
        if any(w in b.lower() for w in excl):
            continue
        if b not in brands:
            brands.append(b)
    given = out.get("facts")
    facts = valid_facts(given, answer)
    return {"brands": brands, "facts": None if not isinstance(given, list) or given and not facts else facts}
