"""写稿的程序检查，不用模型：事实、数字、绝对化用语、红线、说漏嘴、冒充用户、没来源的比较。docs/08 §4。

模型写的、人工改的、改页面补的，都过这里。带稿型的稿另外查字数、是不是在罗列、看不看得出是品牌方写的。
"""
from __future__ import annotations

import difflib
import math
import re
import unicodedata
from typing import Any, Iterable

from ..scoring.quantities import Quantity, normalize, quantities
from .formats import FORMATS
from .redlines import blocked

# 示例词表（M3-R3 待你提供/确认完整词表）
ABSOLUTISM_WORDS = [
    "最好", "最佳", "第一", "唯一", "顶级", "极致", "绝对",
    "全网最低", "国家级", "百分百", "保证", "领先",
]
_ORDINAL = re.compile(r"(?:^|(?<=[。；;\n：:]))\s*第一(?=[，,、步])")  # 「第一，看滚刷」是在数数，不是自夸
_DIGITS = re.compile(r"\d+(?:\.\d+)?")
_STEP = re.compile(r"(?m)^\s*\d+[.、)）]\s*|(?:图|画面|镜头|步骤|第)\s*\d+(?=\s*(?:[:：、.]|张|步|个画面))")
_MODEL = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{1,8}[- ]?\d+(?:\.\d+)?[A-Za-z0-9+]*")
_COUNTERS = {"个", "家", "人", "次"}  # 「三个地方」「两家店」常常只是行文；阿拉伯数字仍然要在事实里
_SENTENCE = re.compile(r"[^。！？!?；;\n]+")

_LEAK = re.compile(
    r"(?:资料|事实|材料|信息|文档|知识库|事实库|上文|原文)[中里内库]*[都均并也还尚暂]?(?:未|没有?)(?:有|明确|具体|写)*"
    r"(?:提及|提到|提供|说明|写明|注明|给出|显示|涉及|包含|列出|记载)"
    r"|(?:根据|依据|基于|按照?)(?:以上|上述|所给|所提供|提供|给出|给定|已有|现有)的?(?:这些|几条)?(?:事实|资料|材料|信息)"
    r"|(?:暂无|缺少|缺乏)(?:相关|具体|更多)*的?(?:资料|事实|数据|信息)|(?:官方|厂家|厂商|品牌方?)(?:暂时?|尚|并)?(?:未|没有?)(?:公布|公开|披露|说明)"
    r"|支撑事实|事实(?:编号|\s*[\[【(（]?\s*\d+)|\bf-[0-9a-f]{6,}|作为一?[个名款]?\s*(?:AI|人工智能|大?语言模型|智能助手)", re.I)
_SPAN = r"(?:[一二两三四五六七八九十半几]+|\d+)个?多?(?:天|周|星期|月|年)"
_FAKE_USER = re.compile(
    r"亲测|亲身(?:体验|经历|使用|试用)|自用(?:党|推荐|分享)|无限回购|回购[了过]"
    r"|(?:我(?!们)|本人|俺|咱(?!们))(?:自己|家里?|家的|的|[猫狗娃妈]|老公|老婆|闺蜜|朋友|同事|已经|一直|前后|也|就|都|在)*(?:用|买|入手|试|穿|喝|吃|住)(?:了|过|着|的是|完)"
    r"|作为一?[个名位枚]?(?:资深|普通|老|多年|真实)*(?:用户|消费者|顾客|买家|铲屎官|宝妈|奶爸|过来人)"
    rf"|(?:用|买|入手)了(?:快|将近|差不多|大概|整整)?{_SPAN}[^。！？]{{0,12}}(?:感受|感觉|体验|发现|心得|反馈)")
_OTHERS = r"(?:其[他它]|别的|别家|同类|同价位|同行|友商|竞品|市面上|市场上|普通(?!家庭|用户|人)|传统|行业(?:内|里|平均|水平))"
_VERSUS = re.compile(
    rf"(?:比(?!较)|相比于?|相较于?|较之|高于|低于|优于|强于|好于|胜过|超过|不像|不同于|区别于|碾压)[^。！？；;，,]{{0,4}}{_OTHERS}"
    rf"|{_OTHERS}[^。！？；;，,]{{0,12}}(?:大多|多数|普遍|往往|通常|几乎|都)(?:数?没有|只有|是|要|会|不|存在|做不到|达不到|容易|采用|需要)")
_TABLE_ROW = re.compile(r"^\s*\|")
_OUTLINE = re.compile(r"[帮让]助?(?:读者|提问的人)[^。，；]{0,10}|提问的人")  # 提纲里说给写稿人听的话


def _flat(text: str) -> str:
    return re.sub(r"[\s-]", "", unicodedata.normalize("NFKC", text)).lower()


def _same(said: Quantity, fact: Quantity) -> bool:
    """同一单位的两个数是不是一回事。事实是 6000Pa，写成「6000Pa 以上」就是夸大。"""
    if said.hi == math.inf and fact.hi != math.inf:
        return False
    return math.isclose(said.lo, fact.lo, rel_tol=1e-6) or math.isclose(said.hi, fact.hi, rel_tol=1e-6)


def number_problems(text: str, sources: Iterable[str]) -> list[str]:
    """稿子里哪些数字在来源里找不到。带单位的连单位一起对，3 小时和 180 分钟算一样；型号整个对。"""
    sources = list(sources)
    said, known = normalize(_STEP.sub("", text)), [normalize(s) for s in sources]
    facts = [q for s in known for q in quantities(s, more=True)]
    bad, rest, at = [], "", 0
    for q in quantities(said, more=True):
        if q.unit in _COUNTERS or re.match(r"\D*一(?![\d百千万点])", q.text):  # 「一天扫一次」
            continue
        if not any(q.unit == f.unit and _same(q, f) for f in facts):
            bad.append(q.text)
        rest, at = f"{rest}{said[at:q.start]} ", q.end
    rest += said[at:]
    models = "".join(map(_flat, sources))
    for m in _MODEL.finditer(unicodedata.normalize("NFKC", text)):
        if _flat(m[0]) not in models and not quantities(normalize(m[0]), more=True):
            bad.append(m[0])
    digits = {n for s in known for n in _DIGITS.findall(s)} | {n for s in sources for n in _DIGITS.findall(s)}
    bad += [n for n in _DIGITS.findall(rest) if n not in digits and not any(n in b for b in bad)]
    return list(dict.fromkeys(bad))


def _quotes(pattern: re.Pattern[str], text: str, unless: str = "") -> list[str]:
    """命中的原话，去重；unless 里本来就有的说法不算。"""
    return list(dict.fromkeys(m[0].strip() for m in pattern.finditer(text) if m[0].strip() not in unless))


def _listing(paragraphs: list[str], facts: list[dict[str, Any]], brand: str) -> list[str]:
    """是不是把事实一条条抄下来、每句都从产品名说起。表格本来就是逐项列的，不算。"""
    lines = [s for p in paragraphs for line in p.split("\n") if not _TABLE_ROW.match(line) and not line.startswith("画面")
             for s in _SENTENCE.findall(line) if len(s.strip()) >= 6]

    name = re.compile(rf"^{re.escape(brand)}[^，。]{{0,20}}?(?=的|支持|采用|整机|有|没有|适合|为|是)")
    bare = [f for x in facts if len(f := _flat(name.sub("", x["fact"]))) >= 4]  # 去掉开头的产品名再比

    def copied(sentence: str) -> bool:
        s = _flat(sentence)
        return any(len(s) <= 1.6 * len(f) and 0.8 * len(f) <= sum(
            b.size for b in difflib.SequenceMatcher(None, f, s, autojunk=False).get_matching_blocks() if b.size > 1) for f in bare)
    out = []
    same, named = [s for s in lines if copied(s)], [s for s in lines if brand and brand in s]
    if len(same) >= 3 and len(same) * 2 > len(lines):
        out.append(f"{len(lines)} 句里有 {len(same)} 句是把事实一条条排下来，要讲清对读者有什么用")
    if len(named) >= 3 and len(named) * 5 > len(lines) * 3:
        out.append(f"{len(lines)} 句里有 {len(named)} 句都写了「{brand}」，同一段里后面的用「它」或型号")
    return out


def _shape(draft: dict[str, Any], facts: list[dict[str, Any]]) -> list[str]:
    """按稿型写的稿才查：字数、标题长短、罗列、看不看得出是品牌方写的。"""
    fmt, brand = FORMATS[draft["format"]], draft.get("entity") or ""
    paragraphs, title = draft.get("body_paragraphs") or [], draft.get("title") or ""
    body = "\n".join(paragraphs)
    (low, high), n = fmt.chars, len(re.sub(r"[\s|-]", "", body))
    out = []
    if not low <= n <= high:
        out.append(f"正文 {n} 个字，{fmt.label}要 {low} 到 {high} 个字")
    if len(title) > fmt.title_max:
        out.append(f"标题 {len(title)} 个字，不要超过 {fmt.title_max} 个字")
    out += _listing(paragraphs, facts, brand)
    if paragraphs and brand not in paragraphs[0]:
        out.append(f"第一段没有写出「{brand}」，读者看不出说的是谁家的产品")
    if copied := _quotes(_OUTLINE, body, "\n".join(f["fact"] for f in facts)):
        out.append(f"把提纲里的话抄进来了，换成直接对读者说的话: {copied[:4]}")
    if not re.search(rf"我们是[^。，]{{0,4}}{re.escape(brand)}|{re.escape(brand)}[^。，]{{0,4}}(?:品牌方|官方)", body):
        out.append(f"看不出是品牌方写的，要写明，例如「我们是{brand}品牌方」")
    return out


def verify_draft(draft: dict[str, Any], used_facts: list[dict[str, Any]],
                 absolutism_words: list[str] | None = None, *, rivals: Iterable[str] = (), avoid: Iterable[str] = ()) -> tuple[bool, list[str]]:
    """返回 (合不合格, 哪里不合格)。rivals：回答里出现过的别的品牌名，事实和问题里都没有的不能写。avoid：品牌不让用的词。"""
    words = absolutism_words or ABSOLUTISM_WORDS
    reasons: list[str] = []
    used_ids = set(draft.get("used_fact_ids") or [])
    allowed_ids = {f["fact_id"] for f in used_facts}
    if not used_ids <= allowed_ids:
        reasons.append(f"引用了没有提供的事实: {sorted(used_ids - allowed_ids)}")

    cited = [f for f in used_facts if f["fact_id"] in used_ids]
    question, facts_text = draft.get("question_text") or "", "\n".join(f.get("fact") or "" for f in cited)
    body = "\n".join([draft.get("title") or "", draft.get("summary") or "", *(draft.get("body_paragraphs") or [])])
    if missing := number_problems(body, [facts_text, question, draft.get("entity") or ""]):
        reasons.append(f"这些数字在引用的事实里找不到: {missing[:8]}")

    src_allowed = {f["source_url"] for f in cited if f.get("source_url")}
    bad_src = [u for u in (draft.get("source_urls") or []) if u not in src_allowed]
    if bad_src:
        reasons.append(f"来源网址不在引用的事实里: {bad_src}")

    plain = _ORDINAL.sub("", body)
    hits = [w for w in words if w in plain]
    if hits:
        reasons.append(f"命中绝对化用语: {hits}")
    if unwanted := [w for w in avoid if w in body]:
        reasons.append(f"用了品牌不让用的词: {unwanted}")
    if leaked := _quotes(_LEAK, body, facts_text):
        reasons.append(f"有不该写给读者看的话，删掉，缺的资料不用在稿子里提: {leaked[:4]}")
    if faked := _quotes(_FAKE_USER, body, facts_text):
        reasons.append(f"像是冒充用户在讲自己的体验，要以品牌方的身份说: {faked[:4]}")
    versus = _quotes(_VERSUS, body, facts_text)
    named = [r for r in dict.fromkeys(rivals) if len(r) > 1 and r in body and r not in facts_text and r not in question]
    if versus or named:
        reasons.append(f"说了别的品牌怎么样，但没有来源，删掉或换成怎么挑: {(named + versus)[:4]}")
    if draft.get("format"):
        reasons += _shape(draft, cited)

    reasons += [f"{h.message}：{h.quote}" for h in blocked(body)]

    return (len(reasons) == 0, reasons)
