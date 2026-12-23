"""改前改后的对比：并排显示用，也用来找出这次改了哪些文字。纯计算。"""
from __future__ import annotations

import difflib
from typing import Any


def _pieces(a: str, b: str) -> tuple[list[list[Any]], list[list[Any]]]:
    """两段文字各自切成 [[文字, 有没有改]]。差别太大时整段标成改过，不标零碎的字。"""
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if a == b:
        return [[a, False]], [[b, False]]
    if not a or not b or sm.ratio() < 0.5:
        return ([[a, True]] if a else []), ([[b, True]] if b else [])
    left, right = [], []
    for op, i, j, x, y in sm.get_opcodes():
        if j > i:
            left.append([a[i:j], op != "equal"])
        if y > x:
            right.append([b[x:y], op != "equal"])
    return left, right


def diff_rows(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """逐段对齐：[{where, changed, before, after}]。移动的段落在原位置和新位置各出现一次。"""
    a, b = before.get("body_paragraphs") or [], after.get("body_paragraphs") or []
    pairs = [("标题", before.get("title") or "", after.get("title") or ""),
             ("摘要", before.get("summary") or "", after.get("summary") or "")]
    for _, i, j, x, y in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        for k in range(max(j - i, y - x)):
            pairs.append(("正文", a[i + k] if i + k < j else "", b[x + k] if x + k < y else ""))
    rows = []
    for where, old, new in pairs:
        if old or new:
            left, right = _pieces(old, new)
            rows.append({"where": where, "changed": old != new, "before": left, "after": right})
    return rows


def changed_text(before: dict[str, Any], after: dict[str, Any]) -> str:
    """改后内容里和原来不一样的标题、摘要和段落。"""
    old = {before.get("title"), before.get("summary"), *(before.get("body_paragraphs") or [])}
    new = [after.get("title"), after.get("summary"), *(after.get("body_paragraphs") or [])]
    return "\n".join(s for s in new if s and s not in old)
