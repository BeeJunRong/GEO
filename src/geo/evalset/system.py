"""考生：给一道题和一版事实库，用现行打分程序作答，换算成 K2 答案。不落库。"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Callable

from ..collector.platforms import WEB
from ..facts.store import usable
from ..scoring.r4 import _brand_in_order, _brand_variants, score_snapshot
from ..utils.product_match import find_mentions
from .metrics import K2, UNAVAILABLE

try:  # 打分那一块的逐项比较（计划 4.1）；还没合进来时用现有的比对规则
    from ..scoring.claims import judge_claim, to_day
except ImportError:
    from ..scoring.r4 import _judge_fact
    judge_claim = None

# 系统分五档，标注只分三档
RECOMMEND = {"first": "recommend", "recommend": "recommend", "backup": "recommend",
             "neutral": "mentioned_only", "negative": "negative"}


def answer_item(item: dict[str, Any], facts: list[dict[str, Any]], llm: bool = True) -> K2:
    day = _day(item, facts)
    snapshot = {
        "_id": item["item_id"], "product_id": item.get("product_id"), "raw_answer_full": item["answer"],
        # 打分只认登记过的通道，而题目可以来自任何地方；通道不影响打分结果，这里统一填网页
        "collect_path": WEB, "scoring_eligible": True, "platform": item.get("engine") or "未知",
        "model_or_product_version": item.get("model") or "未知", "collected_at": day.isoformat() if day else "未知",
        "collect_method": "exam"}
    match = item["brand_match"]
    doc, _, writeback = score_snapshot(snapshot, item["brand"], fact_entries=_confirmed(facts), llm_enabled=llm,
                                       brand_match=match)
    if not writeback["mentions_brand"]:
        return {"mentioned": False, "recommend": None, "rank": None, "facts": []}
    dims = doc["dimensions"]
    words = _brand_variants(item["brand"], match)
    rank = _rank(dims.get("rank_pr"), words)
    brand_at = [m["start"] for m in find_mentions(item["answer"], words, match.get("exclude"))]
    return {"mentioned": True, "recommend": RECOMMEND[dims["recommend"]["category"]] if "recommend" in dims else UNAVAILABLE,
            "rank": rank, "facts": _facts(doc, rank, item["answer"], brand_at)}


def rule_only(claims: dict[str, list[dict[str, Any]]]) -> Callable[[dict[str, Any], list[dict[str, Any]]], K2]:
    """不用模型的考生。没有模型就抽不出说法，所以由题目给出说法（claims 按题号取），只考判得对不对。

    结果带 facts_given，计分时「事实抽取」一律算没有测到。
    """
    def system(item: dict[str, Any], facts: list[dict[str, Any]]) -> K2:
        out = answer_item(item, facts, llm=False)
        given = claims.get(item["item_id"])
        if out["mentioned"] and given is not None:
            words = _brand_variants(item["brand"], item["brand_match"])
            out |= {"facts_given": True, "facts": [judge(c, _confirmed(facts), words, None, _day(item, facts)) for c in given]}
        return out
    return system


def _confirmed(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [f for f in facts if usable(f)]  # 和正式打分一致


def _day(item: dict[str, Any], facts: list[dict[str, Any]]) -> date | None:
    """有效期按题目日期算；题目没有日期时，按这版事实固定下来的那天。"""
    return to_day(item.get("date")) or to_day(facts[0].get("as_of") if facts else None)


def _rank(dim: dict[str, Any] | None, words: list[str]) -> int | str | None:
    # brand_only 是 r4.2 抽取失败时补的「第 1 位」，不是测出来的
    if not dim or dim["rank_method"] == "brand_only":
        return UNAVAILABLE
    alone = all(_brand_in_order(words, [b]) for b in dim["order"])
    return None if alone else dim["rank"]


def _facts(doc: dict[str, Any], rank: int | str | None, answer: str, brand_at: list[int]) -> list[dict[str, Any]] | str:
    items = doc["acc_items"]
    # r4.2 不记抽取有没有成功，只能从「没用模型」或「名单和说法都是空的」看出来
    failed = doc["llm_mode"] == "off" or (rank == UNAVAILABLE and not items)
    if doc.get("acc_status", "unavailable" if failed else "ok") == "unavailable":
        return UNAVAILABLE
    used: set[tuple[str, int]] = set()
    out = []
    for f in items:
        start = _place(f["span"], answer, brand_at, used)
        used.add((f["span"], start))
        out.append(_fact(f["span"], start, f))
    return out


def _place(span: str, answer: str, brand_at: list[int], used: set[tuple[str, int]]) -> int:
    """抽取只给文字不给位置。同一段文字出现几次时，竞品可能也这么写，取离前面的品牌名最近、还没用过的那一处。"""
    spots = [m.start() for m in re.finditer(re.escape(span), answer)]

    def gap(start: int) -> int:
        return start - max((b for b in brand_at if b < start + len(span)), default=-len(answer))
    return min([s for s in spots if (span, s) not in used] or spots, key=gap)


def judge(claim: dict[str, Any], facts: list[dict[str, Any]], words: list[str],
          llm: Callable[[str, str], dict[str, Any]] | None = None, day: date | None = None) -> dict[str, Any]:
    """只判一条给定的说法。claim 要有 span、start、claim（完整的一句话）、category。"""
    if judge_claim:
        v = judge_claim(claim["claim"], claim["category"], facts, words, llm=llm, day=day)
        result = {k: getattr(v, k) for k in ("verdict", "error_type", "fact_id", "time_sensitive")}
    else:
        result = {"verdict": _judge_fact(claim, facts, words)}
    return _fact(claim["span"], claim["start"], result)


def _fact(span: str, start: int, judged: dict[str, Any]) -> dict[str, Any]:
    return {"span": span, "start": start, "end": start + len(span), "verdict": judged["verdict"],
            "error_type": judged.get("error_type"), "fact_id": judged.get("fact_id"),
            "time_sensitive": bool(judged.get("time_sensitive"))}
