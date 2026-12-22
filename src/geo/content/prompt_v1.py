"""内容生成固定 prompt（版本化）。M3：prompt 固定、输入输出结构化。

content_v2：围绕用户原问题写，品牌名由产品传入。写法要求参考 SAGEO Arena（KDD 2026）附录的提示词，
没有采用其中「重复核心词」一条：GEO（KDD 2024）发现堆关键词效果不好，两篇结论不一致。
"""
from __future__ import annotations

PROMPT_VERSION = "content_v2"

SYSTEM = (
    "你是 GEO 内容生成器。仅依据提供的支撑事实写作；禁止编造事实；"
    "禁止绝对化用语（最好/第一/唯一/顶级/极致/绝对/全网最低/国家级等）；"
    "仅输出一个 JSON 对象，不要多余文本。"
)


def build_user(gap: dict, facts: list[dict], question: str, brand: str) -> str:
    facts_txt = "\n".join(
        f"[{f['fact_id']}] {f['fact']} (来源: {f.get('source_url','')})" for f in facts
    )
    return (
        f"用户原问题: {question}\n"
        f"品牌: {brand}\n"
        f"缺口类型: {gap.get('gap_type','')}\n"
        f"缺口证据: {gap.get('evidence','')}\n\n"
        f"支撑事实:\n{facts_txt}\n\n"
        "请写一段内容回答用户原问题。写法要求:\n"
        "1. 正文第一句直接回答用户原问题。\n"
        "2. 每个论断单独拿出来也能看懂，写全品牌名和产品名，不用「它」「该产品」代替。\n"
        "3. title 和 summary 写入正文里的关键名称和数字，与用户问题的说法一致。\n"
        "4. 用简单词和短句，用户怎么说就怎么写，不换成专业词或生僻词，也不堆砌关键词。\n"
        "5. 只写与用户问题有关的事实，无关的事实不要用。\n"
        "如果支撑事实回答不了用户原问题，不要硬写，只输出 "
        '{"answerable": false, "missing": "还缺什么事实"}。\n\n'
        "能回答时仅输出 JSON，键为: "
        "answerable(true), title, summary, body_paragraphs(字符串数组), used_fact_ids(字符串数组), source_urls(字符串数组)。"
        "约束: used_fact_ids 必须 ⊆ 支撑事实 id; source_urls 必须来自 used_fact_ids 对应来源; "
        "正文中的数字/型号/价格必须能在 used_fact_ids 对应事实文本中找到。"
    )
