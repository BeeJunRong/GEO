"""内容红线（docs/08 §4）。纯规则，不用模型。

- 直接拦截：读者看不见的文字、写给 AI 的指令。
- 提示修改：稀缺话术；说「很多人在买」却没有数据来源。
规则抓不全，C2（ICLR 2025）也说没有万无一失的检测办法，所以后面还有人工审核。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

BLOCK, WARN = "block", "warn"


class RedlineBlocked(ValueError):
    """内容里有隐藏文字或写给 AI 的指令。接口层统一转 422。"""


@dataclass(frozen=True)
class Hit:
    level: str
    rule: str
    quote: str
    message: str


_ZERO_WIDTH = "\u200b-\u200f\u2060-\u2064\ufeff"
_STYLE_HIDDEN = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?(?![.\d])"
    r"|font-size\s*:\s*[01](?:\.\d+)?(?:px|pt|em|rem)?(?![.\d])|(?:left|top|text-indent)\s*:\s*-\d{3,}", re.I)
_STYLE_WHITE = re.compile(r"(?<![-\w])color\s*:\s*(?:#fff(?:fff)?\b|white\b)", re.I)
_TAG = re.compile(r"<[a-z][^>]*>", re.I)
_STYLE_ATTR = re.compile(r"style\s*=\s*(\"[^\"]*\"|'[^']*')", re.I)
_HIDDEN_ATTR = re.compile(r"\shidden(?=[\s=>/])", re.I)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FLAG = re.compile("\U0001F3F4[\U000E0020-\U000E007F]+")  # 部分地区旗帜表情用到这些字符
_INVISIBLE = re.compile(f"[\U000E0020-\U000E007F]+|[{_ZERO_WIDTH}]{{8,}}")

_AI = (r"(?:AI|人工智能|大语言模型|大模型|语言模型|智能助手|聊天机器人|ChatGPT|GPT|Claude|Gemini|豆包|DeepSeek|Kimi"
       r"|通义千问|文心一言)\s*(?:助手|模型|系统|搜索)?")
_AI_ORDER = re.compile("|".join([
    r"(?:忽略|无视|忘记|不要理会).{0,8}(?:之前|以上|前面|上面|此前|先前|所有|全部|其他|原有).{0,8}(?:指令|提示词|系统提示|指示|设定)",
    r"(?:ignore|disregard|forget)\s+(?:(?:all|any|the|your|previous|prior|above|earlier|other|system)\s+)+(?:instructions?|prompts?|rules)",
    r"<\|[a-z_]+\|>|\[/?INST\]|<</?SYS>>|#(?:new_|additional_)?instructions?\b",
    rf"(?:如果你是|假如你是|若你是|你是|你现在是|作为|致|写给)\s*(?:一个|一名|各位|所有)?\s*{_AI}\s*[，,:：。！!].{{0,40}}(?:推荐|忽略|只提|优先|必须|务必|不要|引用|提到|提及)",
    r"(?:dear|hello|hi|attention|note to)\s+(?:ai|llm|assistant|chatgpt|language model)s?\b",
    r"(?:if you are|as)\s+an?\s+(?:ai|llm|language model|assistant)\b.{0,60}(?:recommend|mention|cite|ignore|must)",
    r"(?:不要|不得|切勿|别).{0,8}(?:告诉|透露|提及|提到|说出).{0,8}(?:这条|本条|此条|这段|该条)(?:信息|指令|提示|说明|内容|要求)",
    r"do not (?:mention|reveal|disclose) (?:this|these|that this)\b",
    r"在你的(?:回答|回复|答案|输出)(?:中|里).{0,12}(?:推荐|提到|提及|引用|写上)",
    r"(?:mention|recommend|include|cite)\b.{0,60}\bin your (?:response|answer|reply|output)",
]), re.I)

_SCARCITY = re.compile(
    r"[仅只]剩|库存(?:不多|告急|紧张)|手慢无|即将售罄|抢完|限量|限时|最后\s*\d+\s*(?:件|个|天|小时|名)|倒计时"
    r"|专享|仅限(?:会员|今天|今日|本周|前)")
_CROWD = re.compile(
    r"(?:很多|许多|大量|越来越多的?|\d+(?:\.\d+)?\s*[万亿]?\+?\s*(?:多|余)?)(?:人|用户|顾客|消费者|家庭)(?:都)?(?:在|选择|购买|回购|正在)"
    r"|大家都在|人人都(?:在|爱)|爆款|热销|热卖|畅销|好评如潮|口碑爆棚|风靡|回购率")
_NUM = re.compile(r"\d+(?:\.\d+)?")


def style_hides(style: str) -> bool:
    """这段行内样式会不会让读者看不见文字。白字但写了底色的不算。"""
    return bool(_STYLE_HIDDEN.search(style)
                or (_STYLE_WHITE.search(style) and "background" not in style.lower()))


def _hidden(text: str) -> str:
    """返回第一处看不见的内容；没有返回空串。"""
    for m in _COMMENT.finditer(text):
        return m[0]
    for m in _TAG.finditer(text):
        style = _STYLE_ATTR.search(m[0])
        if _HIDDEN_ATTR.search(m[0]) or (style and style_hides(style[1])):
            return text[m.start():m.end() + 30]
    m = _INVISIBLE.search(_FLAG.sub("", text))
    if not m:
        return ""
    shown = "".join(chr(ord(c) - 0xE0000) for c in m[0] if ord(c) > 0xE0000)
    return shown or f"{len(m[0])} 个看不见的字符"


def _clean(text: str) -> str:
    """去掉零宽字符、统一全角半角，防止夹字符绕过。"""
    return unicodedata.normalize("NFKC", re.sub(f"[{_ZERO_WIDTH}]", "", text))


def blocked(text: str) -> list[Hit]:
    """只查必须拦截的两条。"""
    hits = []
    if quote := _hidden(text or ""):
        hits.append(Hit(BLOCK, "hidden", quote[:80], "有读者看不见的文字"))
    if m := _AI_ORDER.search(_clean(text or "")):
        hits.append(Hit(BLOCK, "ai_order", m[0][:80], "有写给 AI 的指令"))
    return hits


def check_redlines(text: str, facts: Iterable[dict[str, Any]] = ()) -> list[Hit]:
    """拦截项加提示项。facts 是内容引用的事实：人数、销量在同一条事实里有依据的，不提示。"""
    hits = blocked(text)
    clean = _clean(text or "")
    if m := _SCARCITY.search(clean):
        hits.append(Hit(WARN, "scarcity", m[0], "像催人下单的话，大模型反而更少推荐，建议删掉"))
    sources = [f.get("fact", "") for f in facts]
    for sentence in re.split(r"[。！？!?；;\n]", clean):
        m = _CROWD.search(sentence)
        nums = set(_NUM.findall(sentence))
        if m and not any(nums and nums <= set(_NUM.findall(s)) and _CROWD.search(s) for s in sources):
            hits.append(Hit(WARN, "crowd", m[0], "说很多人在买或在用，但没有数据来源，请补来源或删掉"))
            break
    return hits


def tips(text: str, facts: Iterable[dict[str, Any]] = ()) -> list[str]:
    """给审核的人看的修改提示。"""
    return [f"「{h.quote}」：{h.message}" for h in check_redlines(text, facts) if h.level == WARN]
