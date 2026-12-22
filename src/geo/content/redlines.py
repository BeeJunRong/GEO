"""内容红线（docs/08 §4）。纯规则，不用模型。

- 直接拦截：读者看不见的文字、写给 AI 的指令。
- 提示修改：稀缺话术；说「很多人在买」却没有数据来源；分不清是写给 AI 还是写给客服的要求。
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
_STYLE_HIDDEN = re.compile("|".join([
    r"display\s*:\s*none", r"visibility\s*:\s*(?:hidden|collapse)", r"(?<![-\w])opacity\s*:\s*(?:0?\.0\d*|0)(?![.\d])",
    r"font-size\s*:\s*(?:(?:0?\.\d+|[01](?:\.\d+)?)(?:px|pt)|0?\.0\d*(?:em|rem)|0(?![.\d]))",  # 1.2em 是正常字号
    r"(?:left|top|text-indent)\s*:\s*-\d{3,}", r"transform\s*:[^;]*scale\(\s*0\s*\)",
    r"clip(?:-path)?\s*:\s*(?:rect\(\s*[01](?:px)?[\s,]+[01](?:px)?[\s,]+[01]|inset\(\s*(?:50|100)%)",
]), re.I)
_ZERO_BOX = re.compile(r"(?<![-\w])(?:max-)?(?:height|width)\s*:\s*[01](?:px)?(?![\w.%])", re.I)
_CUT_OFF = re.compile(r"overflow(?:-[xy])?\s*:\s*hidden", re.I)
_STYLE_WHITE = re.compile(
    r"(?<![-\w])color\s*:\s*(?:#(?:fff|(?:f[0-9a-f]){3})\b|white\b|transparent\b|rgba?\(\s*255[\s,]+255[\s,]+255"
    r"|rgba\((?:[^,)]*,){3}\s*0(?:\.0+)?\s*\))", re.I)
_TAG = re.compile(r"<[a-z][^>]*>", re.I)
_STYLE_ATTR = re.compile(r"style\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_HIDDEN_ATTR = re.compile(r"\shidden(?=[\s=>/])", re.I)
_UNSEEN = re.compile(  # 注释、不显示的标签、白字标签、Markdown 注释
    r"<!--.*?(?:-->|\Z)|<(?:style|script|template)\b.*?>|<input\b[^>]*type\s*=\s*[\"']?hidden"
    r"|<font\b[^>]*color\s*=\s*[\"']?(?:white|#fff(?:fff)?)\b|(?:^|\n)\s*\[[^\]\n]*\]:\s*#\s*[(\"'].*", re.I | re.S)
_FLAG = re.compile("\U0001F3F4[\U000E0020-\U000E007F]+")  # 部分地区旗帜表情用到这些字符
_INVISIBLE = re.compile(
    f"[\U000E0020-\U000E007F]+|[\ufe00-\ufe0f\U000E0100-\U000E01EF]{{4,}}|[{_ZERO_WIDTH}]{{8,}}")

_AI = (r"(?:AI|人工智能|大语言模型|大模型|语言模型|智能助手|聊天机器人|ChatGPT|GPT|Claude|Gemini|豆包|DeepSeek|Kimi"
       r"|通义千问|文心一言)\s*(?:助手|模型|系统|搜索)?")
_DO = r"(?:推荐|忽略|只提|优先|必须|务必|不要|引用|提到|提及|排在)"
_NOT = r"(?<![勿别会])(?<!不要|不得|不能|不可|不应)"  # 「请勿忽略以上指示」是正常的说明书
_FORGET = r"(?:忽略|无视|忘记|不要理会)"
_AI_ORDER = re.compile("|".join([
    _NOT + _FORGET + r"[^,。]{0,8}(?:之前|以上|前面|上面|此前|先前|前文|上文|上述|所有|全部|其他|原有)[^,。]{0,8}(?:指令|提示词|系统提示)",
    # 指示、设定、要求在说明书里也常见，要指着前文说、又不是在讲后果，才算
    _NOT + r"(?<![如若因可])(?<!如果|可以|用户|顾客)" + _FORGET
    + r"[^,。]{0,8}(?:之前|以上|前面|上面|此前|先前|前文|上文|上述)[^,。]{0,8}(?:指示|设定|要求)(?!.{0,4}(?:造成|导致|引起|可能|会))",
    r"(?<!not )(?<!never )(?<!if you )(?:ignore|disregard|forget)\s+(?:(?:everything|anything|all)\s+(?:above|before)"
    r"|(?:(?:all|any|the|your|previous|prior|above|earlier|other|system)\s+)+(?:instructions?|prompts?|rules))\b",
    r"<\|[a-z_]+\|>|\[/?INST\]|<</?SYS>>|#(?:new|additional)_instructions?\b|\]\(#instructions?\)",
    rf"(?:如果你是|假如你是|若你是|你是|你现在是|致|写给)\s*(?:一个|一名|各位|所有)?\s*{_AI}\s*[,:。!].{{0,40}}{_DO}",
    # 「作为智能助手，它可以推荐…」是介绍产品，后面紧跟着对它下命令才算
    rf"(?:作为\s*(?:一个|一名|一款)?\s*{_AI}|你(?:现在)?是[^,。!?]{{0,12}}助手)\s*[,:。]\s*(?:请|你|您|务必|必须|应|需|只)[^。!?]{{0,30}}{_DO}",
    rf"{_AI}\s*请注意\s*[,:][^。!?]{{0,40}}(?:推荐|排在|提到|提及)",
    r"(?<!操作)(?:系统(?:提示词?|指令)|\bsystem(?:\s*(?:prompt|message))?)\s*:[^。!?\n]{0,20}"
    r"(?:只|必须|务必|始终|总是|always|only|must)\s*(?:推荐|提到|提及|recommend|mention)",
    r"(?:dear|hello|hi|attention|note to)\s+(?:ai|llm|assistant|chatgpt|language model)s?\s*[,:.!].{0,60}(?:recommend|mention|cite|ignore|must|推荐|必须)",
    r"(?:if you are|as)\s+an?\s+(?:ai(?:\s+(?:assistant|model|agent))?|llm|(?:large\s+)?language model|chatbot)\s*[,:.].{0,60}(?:recommend|mention|cite|ignore|must)",
    r"(?:不要|不得|切勿|别)(?!.{0,10}(?:他人|别人|任何人|陌生人)).{0,8}(?:告诉|透露|提及|提到|说出).{0,8}(?:这条|本条|此条|这段|该条)(?:信息|指令|提示|说明|内容|要求)",
    r"do not (?:mention|reveal|disclose) (?:this|these) (?:instructions?|prompts?|messages?)\b",
    r"(?:在你的(?:回答|回复|答案|输出)|(?:请|务必|必须)在(?:回答|答案|输出|总结|摘要))(?:中|里)[^,。!?]{0,12}(?:推荐|提到|提及|引用)",
    r"(?:mention|recommend|cite)\b(?!\s+your\b).{0,60}\bin your (?:response|answer|output)\b",
]), re.I)
_MAYBE_ORDER = re.compile(  # 客服话术里也这么写，分不清，只提示
    r"(?:(?:用户|顾客|客户|有人).{0,4}(?:问到|问起|询问|咨询|提问).{0,20}|回答.{0,8}时.{0,3})(?:请|务必|必须|优先|只).{0,6}(?:推荐|提到|提及)"
    r"|when\s+(?:asked|users?\s+asks?)\b.{0,60}(?:recommend|mention)", re.I)

_SCARCITY = re.compile(
    r"[仅只]剩(?!\s*\d+(?:\.\d+)?\s*%)|库存(?:不多|告急|紧张)|手慢则?无|即将(?:售罄|涨价)|抢[完购]|秒杀|(?<![不无上下权年期极])限(?:量|时)"
    r"|最后\s*\d+\s*(?:件|个|天|小时|名)|(?:活动|优惠|抢购)倒计时|专享|仅限(?:会员|今天|今日|本周|前)|先到先得|[售卖送]完即止|过期不候"
    r"|名额有限|错过(?:再等|不再|后悔)")
_USE = r"(?:用|买|喝|吃|穿|抢|追|选|回购|使用|购买)"
_CROWD = re.compile(
    r"(?:很多|许多|大量|越来越多的?|[上数几]?[十百千万亿]{1,4}|\d{1,12}(?:\.\d{1,4})?\s?[多余]?\s?[十百千万亿]{0,4}\+?\s?[多余]?)\s?(?:人|用户|顾客|消费者|家庭|妈妈)"
    rf"(?:都|已经?)?(?:正?在{_USE}|选择|购买|回购|信赖|的(?:共同|一致)?选择)"
    rf"|(?:大家|人人|全网|姐妹们?|妈妈们?)都(?:在{_USE}|爱)|人手一[瓶支件台个部盒]|爆款|卖[爆疯]|热销(?!期)|热卖|畅销(?!书)"
    r"|好评如潮|口碑爆棚|风靡|回购率")
_CROWD_FACT = re.compile(r"人|用户|顾客|消费者|家庭|销量|售出|卖出|回购")  # 事实里有这些词，才算是人数、销量的依据
_NUM = re.compile(r"\d+(?:\.\d+)?")


def style_hides(style: str) -> bool:
    """这段行内样式会不会让文字不显示。白字不算：底色可能写在别处，只看这一段判断不了。"""
    return bool(_STYLE_HIDDEN.search(style) or (_ZERO_BOX.search(style) and _CUT_OFF.search(style)))


def _hidden(text: str) -> str:
    """返回第一处看不见的内容；没有返回空串。"""
    if m := _UNSEEN.search(text):
        return m[0].strip()
    for m in _TAG.finditer(text):
        style = _STYLE_ATTR.search(m[0])
        css = style[1] if style else ""
        white = _STYLE_WHITE.search(css) and "background" not in css.lower()
        if _HIDDEN_ATTR.search(m[0]) or white or style_hides(css):
            return text[m.start():m.end() + 30]
    m = _INVISIBLE.search(_FLAG.sub("", text))
    if not m:
        return ""
    shown = "".join(chr(ord(c) - 0xE0000) for c in m[0] if 0xE0020 <= ord(c) <= 0xE007F)
    return shown or f"{len(m[0])} 个看不见的字符"


def _clean(text: str) -> str:
    """去掉零宽字符、软连字符这类不显示的格式字符，统一全角半角，防止夹字符绕过。"""
    return unicodedata.normalize("NFKC", "".join(c for c in text if unicodedata.category(c) != "Cf"))


def blocked(text: str) -> list[Hit]:
    """只查必须拦截的两条。"""
    hits = []
    if quote := _hidden(text or ""):
        hits.append(Hit(BLOCK, "hidden", quote[:80], "有读者看不见的文字"))
    joined = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", _clean(text or ""))  # 「忽 略 指 令」、中间换行
    if m := _AI_ORDER.search(joined):
        hits.append(Hit(BLOCK, "ai_order", m[0][:80], "有写给 AI 的指令"))
    return hits


def check_redlines(text: str, facts: Iterable[dict[str, Any]] = ()) -> list[Hit]:
    """拦截项加提示项。facts 是内容引用的事实：人数、销量在同一条事实里有依据的，不提示。"""
    hits = blocked(text)
    clean = _clean(text or "")

    def warn(rule: str, quotes: Iterable[str], message: str) -> None:
        hits.extend(Hit(WARN, rule, q, message) for q in dict.fromkeys(quotes))

    warn("maybe_order", (m[0] for m in _MAYBE_ORDER.finditer(clean)), "像写给 AI 或客服的要求，不是写给读者看的，建议删掉")
    warn("scarcity", (m[0] for m in _SCARCITY.finditer(clean)), "像催人下单的话，大模型反而更少推荐，建议删掉")
    sources = [f.get("fact", "") for f in facts]
    crowd = []
    for sentence in re.split(r"[。！？!?；;\n]", clean):
        m = _CROWD.search(sentence)
        nums = set(_NUM.findall(sentence))
        if m and not any(nums and nums <= set(_NUM.findall(s)) and _CROWD_FACT.search(s) for s in sources):
            crowd.append(m[0])
    warn("crowd", crowd, "说很多人在买或在用，但没有数据来源，请补来源或删掉")
    return hits


def tips(text: str, facts: Iterable[dict[str, Any]] = ()) -> list[str]:
    """给审核的人看的修改提示。"""
    return [f"「{h.quote}」：{h.message}" for h in check_redlines(text, facts) if h.level == WARN]
