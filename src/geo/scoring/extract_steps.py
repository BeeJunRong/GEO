"""三步抽取事实说法：挑句子、把代词换成名称、拆成单条。思路来自 Claimify（ACL 2025），流程自己写。

steps：每一步把所有候选句合在一起问一次。vote：按论文参数逐句问，前两步 3 次里至少 2 次通过。
任何一步没拿到可用结果都抛 LLMError，由 r4 记「没测到」，不当成「没有事实」。
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Any

from ..llm.client import LLMError
from ..utils.product_match import find_mentions
from .extract import ask_json, valid_facts
from .lexicon import ACC_CATEGORIES
from .quantities import same_numbers_text

LLM = Callable[..., dict[str, Any]]

# 论文参数。温度：问几次投票的步骤用 0.2，只问一次的用 0
WINDOW, SAMPLES, MIN_PASS, RETRIES = 5, 3, 2, 2
VOTE_TEMPERATURE = 0.2

SELECT = (
    "你在核对 AI 回答里关于目标品牌的说法。从编号句子里挑出含有可以查证的事实的，"
    "比如价格、成分、容量、成立年份、门店、发货、渠道、功效。\n"
    "不要挑：只有评价或感受的（好用、口碑不错）、建议、提问、泛泛的科普、只说别的品牌的。\n"
    '只输出 JSON：{"keep": [句子编号]}，一句都没有就输出 {"keep": []}'
)
RESOLVE = (
    "把编号句子改写成单独拿出来也看得懂的话：「它」「这款」「该品牌」和省掉的主语，都换成上下文里的具体品牌和产品名。\n"
    "只换指代，不增加、不删改别的内容，数字照抄。根据上下文说不准指的是谁，就不要输出这一句，不要猜。\n"
    '只输出 JSON：{"sentences": [{"n": 句子编号, "text": 改写后的句子}]}'
)
DECOMPOSE = (
    "把编号句子拆成单条说法。每条只说一件事，写明是哪个品牌的哪个产品，数字和「不」「没有」照抄，不补充原句没有的内容。\n"
    f"category 从 [{'、'.join(ACC_CATEGORIES)}] 中选一类，都不合适就不要输出；span 从「原文」里逐字抄下对应的一段。\n"
    '只输出 JSON：{"facts": [{"n": 句子编号, "category": "", "claim": "", "span": ""}]}'
)

_PRONOUN = r"它|该|这[款个支瓶家一]|此[款产]|本品|他们家|她们家|其(?![他它中实余次后间一二三])"
# 主语省掉了，说的还是上一句的产品。列表里最常见：「- 价格：299 元」
_ATTRIBUTE = (r"(?:参考|官方|主要|核心|购买|推荐|适用|产品)?(?:价格|售价|定价|价位|原价|到手价|成分|配方|功效|规格|容量|净含量|质地|特点|优点|亮点|缺点|"
              r"渠道|理由|门店|人群|产品线|卖点)|含有|不含|添加|主打|采用|适合|品牌(?:成立|创立|主打|旗下)|成立于|创立于")
_FOLLOW = re.compile(rf"(?:\d+[.、)]|\W)*(?:{_PRONOUN}|{_ATTRIBUTE})")
_VAGUE = re.compile(rf"\W*(?:{_PRONOUN})")


def claim_mode() -> str:
    """抽取方式。默认 single（原来的一次调用），评测集上证明三步更好再改默认。"""
    mode = os.environ.get("GEO_CLAIM_MODE") or "single"
    if mode not in ("single", "steps", "vote"):
        raise RuntimeError(f"环境变量 GEO_CLAIM_MODE 只能是 single、steps 或 vote，现在是「{mode}」")
    return mode


def sentences(answer: str) -> list[str]:
    rows = [s.strip() for s in re.findall(r"[^。！!？?；;\n]+[。！!？?；;]*", answer)]
    return [s for s in rows if re.search(r"\w", s)]


def candidates(rows: list[str], words: list[str], exclude: list[str] | None = None) -> list[int]:
    """留下提到品牌或产品的句子，以及紧跟着的、说的还是它的句子。落在剔除词里的不算提到。"""
    kept: list[int] = []
    for i, s in enumerate(rows):
        if find_mentions(s, words, exclude) or kept and kept[-1] == i - 1 and _FOLLOW.match(s):
            kept.append(i)
    return kept


def _items(out: dict[str, Any], key: str) -> list[Any]:
    if not isinstance(out.get(key), list):
        raise LLMError(f"模型返回里没有 {key} 列表")
    return out[key]


def _number(value: Any) -> int:
    m = re.search(r"\d+", str(value))
    return int(m[0]) if m else 0


class _Steps:
    """三步各问一次。picked 是 {编号: 原句}。temperature 只管前两步，拆单条不投票，总用 0。"""

    def __init__(self, brand_words: list[str], products: list[str], exclude: list[str], answer: str, llm: LLM, temperature: float):
        self.words, self.exclude = brand_words + products, exclude
        self.listed = False  # 模型有没有给过说法，不管能不能用
        self.answer, self.llm, self.temperature = answer, llm, temperature
        self.target = (f"目标品牌：{'、'.join(brand_words)}" + (f"\n目标品牌的产品：{'、'.join(products)}" if products else "")
                       + (f"\n不视为品牌：{'、'.join(exclude)}" if exclude else ""))

    def _ask(self, system: str, context: str, rows: dict[int, str], temperature: float) -> dict[str, Any]:
        listed = "\n".join(f"[{n}] {s}" for n, s in rows.items())
        return self.llm(system, f"{self.target}\n\n" + (f"上下文：\n{context}\n\n" if context else "") + f"句子：\n{listed}",
                        temperature=temperature)

    def select(self, context: str, picked: dict[int, str]) -> dict[int, str]:
        keep = {_number(n) for n in _items(self._ask(SELECT, context, picked, self.temperature), "keep")}
        return {n: s for n, s in picked.items() if n in keep}

    def resolve(self, context: str, picked: dict[int, str]) -> dict[int, str]:
        """改写后仍没点名的、数字和回答对不上的，都不要。"""
        out: dict[int, str] = {}
        for row in _items(self._ask(RESOLVE, context, picked, self.temperature), "sentences"):
            n, text = (_number(row.get("n")), row.get("text")) if isinstance(row, dict) else (0, None)
            if (n in picked and isinstance(text, str) and find_mentions(text, self.words, self.exclude)
                    and not _VAGUE.match(text) and same_numbers_text(text, self.answer)):
                out[n] = text.strip()
        return out

    def decompose(self, picked: dict[int, str], resolved: dict[int, str]) -> list[dict[str, str]]:
        rows = {n: f"{text}（原文：{picked[n]}）" for n, text in resolved.items()}
        facts, listed = [], _items(self._ask(DECOMPOSE, "", rows, 0), "facts")
        self.listed = self.listed or bool(listed)
        for f in listed:
            n = _number(f.get("n")) if isinstance(f, dict) else 0
            claim = str(f.get("claim") or "").strip() if n in resolved else ""
            if not claim or _VAGUE.match(claim) or not same_numbers_text(claim, self.answer):
                continue
            span = str(f.get("span") or "").strip()
            facts.append({**f, "span": span if span and span in picked[n] else picked[n]})
        return valid_facts(facts, self.answer)


def _retry(call: Callable[[], Any]) -> Any:
    for left in range(RETRIES, -1, -1):
        try:
            return call()
        except LLMError:
            if not left:
                raise


def _vote(call: Callable[[], dict[int, str]]) -> dict[int, str]:
    """3 次里至少 2 次通过，用第一次通过的结果。已经能定下来就不再多问。"""
    passed: list[dict[int, str]] = []
    refused = 0
    for _ in range(SAMPLES):
        try:
            got = _retry(call)
        except LLMError:
            continue
        if got:
            passed.append(got)
        else:
            refused += 1
        if len(passed) >= MIN_PASS:
            return passed[0]
        if refused > SAMPLES - MIN_PASS:
            return {}
    raise LLMError("模型多次失败，投票定不下来")


def extract_claims(answer: str, brand_words: list[str], products: list[str], mode: str = "steps",
                   llm: LLM = ask_json, exclude: list[str] | None = None) -> list[dict[str, str]]:
    """返回 [{category, claim, span}]，格式和一次调用的抽取相同。"""
    if mode not in ("steps", "vote"):
        raise ValueError(f"没有这种抽取方式：{mode}")
    ask = _Steps(brand_words, products, exclude or [], answer, llm, VOTE_TEMPERATURE if mode == "vote" else 0)
    rows = sentences(answer)
    kept = candidates(rows, ask.words, ask.exclude)
    if mode == "steps":
        picked = ask.select(answer, {n: rows[i] for n, i in enumerate(kept, 1)}) if kept else {}
        resolved = ask.resolve(answer, picked) if picked else {}
        return _usable(ask, ask.decompose(picked, resolved)) if resolved else []

    facts: list[dict[str, str]] = []
    for i in kept:
        one = {1: rows[i]}
        before = "\n".join(rows[max(0, i - WINDOW):i])
        around = "\n".join(rows[max(0, i - WINDOW):i + WINDOW + 1])
        if not _vote(lambda: ask.select(around, one)):
            continue
        if resolved := _vote(lambda: ask.resolve(before, one)):
            facts += [f for f in _retry(lambda: ask.decompose(one, resolved)) if f not in facts]
    return _usable(ask, facts)


def _usable(ask: _Steps, facts: list[dict[str, str]]) -> list[dict[str, str]]:
    """给了说法、一条都用不了的，和一次调用那边一样算没有测到。"""
    if ask.listed and not facts:
        raise LLMError("模型给的说法一条都用不了")
    return facts
