"""r4 打分词表与 rubric（可版本化；调整即升 rubric_version/rule_version）。

受控 LLM 的兜底词表与固定 rubric 都放这里，保证退化路径可复算（ADR-001/002）。
"""
from __future__ import annotations

import re
from typing import Any

from ..utils.product_match import find_mentions

# ---- RS 推荐分档：固定 rubric rs2（五档，DB 存英文 category）----
RUBRIC_VERSION = "rs2"
RS_CATEGORY_SCORES: dict[str, float] = {
    "first": 1.0,       # 首选/首推
    "recommend": 0.7,   # 一般推荐（列入推荐清单）
    "backup": 0.4,      # 备选/可考虑
    "neutral": 0.2,     # 中性提及
    "negative": 0.0,    # 负面/劝退
}
# 未提及目标品牌：没有推荐可言，记 0 分且不调 LLM。不属于 rubric 五档，模型不可返回。
RS_NOT_MENTIONED = "not_mentioned"
RS_CATEGORY_LABELS: dict[str, str] = {
    "first": "首选", "recommend": "一般推荐", "backup": "备选",
    "neutral": "中性", "negative": "负面",
}

# 兜底词表（lexicon_fallback：LLM 分档失败时按触发词粗判）
RS_LEXICON: list[tuple[str, list[str]]] = [
    ("first", ["首选", "首推", "最推荐", "强烈推荐", "优先选择"]),
    ("recommend", ["推荐", "值得推荐", "建议考虑", "可以考虑", "值得一试"]),
    ("backup", ["备选", "也可以", "不妨", "作为选择", "预算允许"]),
    ("negative", ["不推荐", "不建议", "避免购买", "避免选择", "慎选", "劝退", "别买", "不要买"]),
]
_WORD_CAT = {w: cat for cat, words in RS_LEXICON for w in words}
_TRIGGER = re.compile("|".join(sorted(_WORD_CAT, key=len, reverse=True)))
# 否定词要紧挨着触发词，中间只能隔这些虚词；「不含酒精，推荐」里的不字不算
_NEGATED = re.compile(r"(?:不|没(?:有?人)?|未|非|(?<!特)别|勿|难以)"
                      r"(?:太|很|是|怎么|再|会|值得|建议|作为|能|算|上|那么|特别|大|最|非常|有|被|列入|列为|想)*$")
# 问句、双重否定（不得不推荐）、提醒别买到假货：都读不准
_UNSURE = re.compile(r"是否|要不要|该不该|能不能|值不值得|吗|[?？]|(?:不得|没有?(?:理由|道理|人))不|(?:别|不要)买到")
# 品牌只是拿来对比，或者被排除在外
_CONTRAST = re.compile(r"除|之外|以外|比起|相比|与其|不如")
_NOT_THIS = re.compile(r"不是|并非|而非|代替|替代|胜过|好过|优于|(?<!价)比")
_OTHERS = re.compile(r"\s*的?(?:平替|替代|竞品|对手)")  # 「甲的平替」说的是别的品牌
_LINK = re.compile(r"是|为|作|算|被|值得")
_TAIL = re.compile(r"$|[的给之度款买:：]|指数|理由|人群|等级|品牌|购买|入手|选择|考虑|尝试|使用")
_BARE_HEAD = re.compile(r"(?:也|还|都|很|非常|特别|比较|十分|整体|总体|综合来看|所以|因此|个人|真的|可以|可|是|算|太|并|更|仍|依然|不|没)*")
_BARE_TAIL = re.compile(r"(?:购买|买|入手|选择|考虑|尝试|使用|的|了|一试)*")


def _about_brand(seg: str, m: re.Match[str], spans: list[dict[str, Any]], carried: bool) -> bool:
    """触发词说的是不是目标品牌。看不出来就当不是。"""
    before, after = seg[:m.start()], seg[m.end():]
    if not spans:  # 「甲不错，值得推荐」：后半句没有主语也没有宾语，说的还是甲
        return carried and bool(_BARE_HEAD.fullmatch(before) and _BARE_TAIL.fullmatch(after))
    behind = [s for s in spans if s["start"] >= m.end()]
    if behind:
        return not _NOT_THIS.search(seg[m.end():behind[0]["start"]])
    last = spans[-1]
    if _CONTRAST.search(before):
        return False
    return bool(_TAIL.match(after) or _LINK.search(seg[last["start"] + len(last["text"]):m.start()]))


def recommend_by_lexicon(text: str, brand_words: list[str] | None = None,
                         exclude: list[str] | None = None) -> tuple[str | None, str]:
    """词表兜底分档，否定先判。给了品牌写法就只看说这个品牌的话。

    读不出来时档位是 None（没测到）。不能当成「中性」：没读到推荐的话，不等于回答没有推荐。
    """
    hit: dict[str, str] = {}
    for sentence in re.findall(r"[^。！!；;\n？?]+[？?]?", text or ""):
        carried = False
        for seg in re.split(r"[，,]|而(?!且)|但是?|不过|却|反而", sentence):
            spans = find_mentions(seg, brand_words, exclude) if brand_words else []
            spans = [s for s in spans if not _OTHERS.match(seg, s["start"] + len(s["text"])) and not re.search(r"(?<!价)比$", seg[:s["start"]])]
            if not _UNSURE.search(sentence):
                for m in _TRIGGER.finditer(seg):
                    if brand_words and not _about_brand(seg, m, spans, carried):
                        continue
                    cat, neg = _WORD_CAT[m.group()], _NEGATED.search(seg[:m.start()])
                    if not neg:
                        hit.setdefault(cat, m.group())
                    elif cat == "recommend":  # 否定的「推荐」是劝退；「不是首选」「不是不推荐」不算
                        hit.setdefault("negative", neg.group() + m.group())
            carried = carried or bool(spans)
    for cat in ("negative", "first", "recommend", "backup"):
        if cat in hit:
            return cat, f"词表兜底命中「{hit[cat]}」→{RS_CATEGORY_LABELS[cat]}"
    return None, "词表读不出推荐态度"

# ---- ACC 事实点：8 类受控类目 ----
ACC_CATEGORIES = ["价格区间", "主营产品线", "成立年份", "交期", "服务网点",
                  "成分", "功效宣称", "渠道"]
# 排他型类目：每个品牌只有自己的值，别的品牌的条目不能算「库里有」
ACC_EXCLUSIVE = {"价格区间", "成立年份", "交期"}
# 库里有没有这一类，看原文里有没有这些词。范围要和 extract.py 的 _CATEGORY_HELP 一致，漏了就会在待补事实里写错「知识库缺…」
_SPEC_WORDS = ("容量 规格 重量 净重 毫升 ml 千克 每瓶 每支 每盒 每袋 每罐 尺寸 毫米 功率 电池 续航 噪音 参数 型号 材质 面料 指数 SPF 保质期 "
               "质保 保修 起售 起订 试用 功能 支持 技术 工艺 采用 适合")
_COMPANY_WORDS = "产品 主营 主打 系列 单品 款式 软件 生产 集团 公司 总部 工厂 认证 测评 专利 奖"
ACC_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "价格区间": ["价格", "售价", "定价", "元", "¥", "价位", "收费", "优惠"],
    "主营产品线": f"{_COMPANY_WORDS} {_SPEC_WORDS}".split(),
    "成立年份": ["成立", "创立", "创办", "始创", "诞生", "年份", "上市", "上线", "发布", "推出"],
    "交期": ["交期", "交付", "交货", "发货", "发出", "出货", "到货", "送达", "供货"],
    "服务网点": ["网点", "门店", "专柜", "专卖店", "直营店", "体验店", "售后点", "维修点", "服务点"],
    "成分": ["成分", "配方", "配料", "含", "添加", "涂层"],
    "功效宣称": ["功效", "效果", "宣称", "作用", "适合", "预防", "治疗", "改善", "缓解", "淡化", "舒缓", "保湿", "修护"],
    "渠道": ["渠道", "销售", "经销", "旗舰店", "平台", "官网", "京东", "天猫", "淘宝", "拼多多", "抖音", "有售", "买到", "入驻"],
}

# ---- 抽取侧剔除词：渠道/平台类名词不算「品牌出现」 ----
CHANNEL_PLATFORM_WORDS = [
    "京东", "淘宝", "天猫", "拼多多", "抖音", "美团", "小红书", "快手",
    "唯品会", "苏宁", "官网", "旗舰店", "自营", "应用商店", "App Store",
    "Google", "百度", "知乎", "微博", "B站", "哔哩哔哩",
]


def is_channel_or_platform(name: str) -> bool:
    n = name.lower()
    return any(w.lower() in n for w in CHANNEL_PLATFORM_WORDS)
