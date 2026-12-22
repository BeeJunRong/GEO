"""r4 打分词表与 rubric（可版本化；调整即升 rubric_version/rule_version）。

受控 LLM 的兜底词表与固定 rubric 都放这里，保证退化路径可复算（ADR-001/002）。
"""
from __future__ import annotations

# ---- RS 推荐分档：固定 rubric rs1（五档，DB 存英文 category）----
RUBRIC_VERSION = "rs1"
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
    ("first", ["首选", "首推", "首选品牌", "最推荐", "强烈推荐", "优先选择"]),
    ("recommend", ["推荐", "值得推荐", "建议考虑", "可以考虑", "值得一试"]),
    ("backup", ["备选", "也可以", "不妨", "作为选择", "预算允许"]),
    ("negative", ["不推荐", "不建议", "避免", "慎选", "劝退", "别买"]),
]

def recommend_by_lexicon(text: str) -> tuple[str, str]:
    """词表兜底分档：命中优先取更强档（first>recommend>backup>negative），否则 neutral。"""
    hit: dict[str, str] = {}
    for cat, words in RS_LEXICON:
        for w in words:
            if w in text:
                hit[cat] = w
                break
    for cat in ("first", "recommend", "backup", "negative"):
        if cat in hit:
            return cat, f"词表兜底命中「{hit[cat]}」→{RS_CATEGORY_LABELS[cat]}"
    return "neutral", "词表兜底无触发词→中性"

# ---- ACC 事实点：8 类受控类目 ----
ACC_CATEGORIES = ["价格区间", "主营产品线", "成立年份", "交期", "服务网点",
                  "成分", "功效宣称", "渠道"]
# 排他型类目：同类型有唯一值，条目存在但不匹配即判事实错误
ACC_EXCLUSIVE = {"价格区间", "成立年份", "交期"}
# 类目 → 定位 brand_facts 同类目条目的关键词
ACC_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "价格区间": ["价格", "售价", "定价", "元", "¥", "价位"],
    "主营产品线": ["产品线", "主营", "主打", "系列", "单品"],
    "成立年份": ["成立", "创立", "成立于", "年份", "诞生"],
    "交期": ["交期", "发货", "到货", "供货"],
    "服务网点": ["网点", "门店", "专柜", "售后点"],
    "成分": ["成分", "配方", "含量"],
    "功效宣称": ["功效", "效果", "宣称"],
    "渠道": ["渠道", "销售", "经销", "旗舰店", "平台"],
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
