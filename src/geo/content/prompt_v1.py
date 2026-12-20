"""内容生成固定 prompt（版本化）。M3：prompt 固定、输入输出结构化。"""
from __future__ import annotations

PROMPT_VERSION = "content_v1"

SYSTEM = (
    "你是 GEO 内容生成器。仅依据提供的支撑事实写作；禁止编造事实；"
    "禁止绝对化用语（最好/第一/唯一/顶级/极致/绝对/全网最低/国家级等）；"
    "仅输出一个 JSON 对象，不要多余文本。"
)


def build_user(gap: dict, facts: list[dict]) -> str:
    facts_txt = "\n".join(
        f"[{f['fact_id']}] {f['fact']} (来源: {f.get('source_url','')})" for f in facts
    )
    return (
        f"缺口类型: {gap.get('gap_type','')}\n"
        f"缺口证据: {gap.get('evidence','')}\n"
        f"实体: {gap.get('entity','') or '华为手机'}\n\n"
        f"支撑事实:\n{facts_txt}\n\n"
        "请生成一段优化内容。仅输出 JSON，键为: "
        "title, summary, body_paragraphs(字符串数组), used_fact_ids(字符串数组), source_urls(字符串数组)。"
        "约束: used_fact_ids 必须 ⊆ 支撑事实 id; source_urls 必须来自 used_fact_ids 对应来源; "
        "正文中的数字/型号/价格必须能在 used_fact_ids 对应事实文本中找到。"
    )