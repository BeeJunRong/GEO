"""事实校验 + 绝对化过滤 + 内容红线（M3）。确定性规则，非模型。docs/08 §4。"""
from __future__ import annotations

import re
from typing import Any

from .redlines import blocked

# 示例词表（M3-R3 待你提供/确认完整词表）
ABSOLUTISM_WORDS = [
    "最好", "最佳", "第一", "唯一", "顶级", "极致", "绝对",
    "全网最低", "国家级", "百分百", "保证", "领先",
]
_NUM = re.compile(r"\d+(?:\.\d+)?")


def extract_numbers(text: str) -> set[str]:
    return set(_NUM.findall(text or ""))


def verify_draft(draft: dict[str, Any], used_facts: list[dict[str, Any]],
                 absolutism_words: list[str] | None = None) -> tuple[bool, list[str]]:
    """校验草稿：used_fact_ids ⊆ 输入；正文数字 ↔ used facts；source ⊆ used 来源；绝对化过滤。"""
    words = absolutism_words or ABSOLUTISM_WORDS
    reasons: list[str] = []
    used_ids = set(draft.get("used_fact_ids") or [])
    allowed_ids = {f["fact_id"] for f in used_facts}
    if not used_ids <= allowed_ids:
        reasons.append(f"used_fact_ids 超出输入支撑事实: {sorted(used_ids - allowed_ids)}")

    body = " ".join(draft.get("body_paragraphs") or []) + " " + (draft.get("summary") or "") + " " + (draft.get("title") or "")
    body_nums = extract_numbers(body)
    fact_nums: set[str] = set()
    src_allowed: set[str] = set()
    for f in used_facts:
        if f["fact_id"] in used_ids:
            fact_nums |= extract_numbers(f.get("fact", ""))
            if f.get("source_url"):
                src_allowed.add(f["source_url"])
    missing = sorted(n for n in body_nums if n not in fact_nums)
    if missing:
        reasons.append(f"正文数字未追溯到 used facts: {missing[:8]}")

    bad_src = [u for u in (draft.get("source_urls") or []) if u not in src_allowed]
    if bad_src:
        reasons.append(f"source_urls 超出 used facts 来源: {bad_src}")

    hits = [w for w in words if w in body]
    if hits:
        reasons.append(f"命中绝对化用语: {hits}")

    reasons += [f"{h.message}：{h.quote}" for h in blocked(body)]

    return (len(reasons) == 0, reasons)