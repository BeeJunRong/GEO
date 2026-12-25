"""对比上期（M4）：delta 总分/提及率/位次。确定性规则，非模型。docs/09 §2。

主指标只算不含品牌名的自然原题；含品牌名的问句单列在 base/cur 的 branded 里。
只比两轮都采到、问法也没改过的问句：某一轮只抽了部分题时，题目不同不能直接比。
对照题是没有做过任何优化的问句，单独算：它跟着一起变，说明是平台自己变了，不能算成优化的效果。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..collector.platforms import channel_of
from ..db import col
from ..scoring.engine import RULE_VERSION
from ..scoring.persist import unmeasured
from ..utils.product_match import brand_config, find_mentions
from ..utils.snapshots import is_brand_question, is_core, is_manual, round_filter, same_questions, valid_snapshots
from ..utils.stats import mean_score, percent, wilson


MIN_ANSWERS = 10  # 前后两轮、要看的题和对照题各要有这么多条回答，少了不下结论（工程取舍）


def _round_pairs(version: str, platform: str, round_no: int, product_id: str) -> list[tuple]:
    return valid_snapshots({
        "question_set_version": version, "platform": platform, "collect_round": round_filter(round_no),
        "collect_path": channel_of(platform), "scoring_eligible": True, "is_sample": {"$ne": True},
        "product_id": product_id,
    })


def _round_stats(pairs: list[tuple], round_no: int, product_id: str) -> dict[str, Any]:
    sc = {s["snapshot_id"]: s for s in
          col("scores").find({"rule_version": RULE_VERSION, "product_id": product_id})}
    words, exclude = brand_config(product_id)

    def stats(snaps: list[dict[str, Any]]) -> dict[str, Any]:
        # 两轮都按品牌现在的写法重新找，不用采集时存的结果：中途加过别名会被当成变化
        return _group_stats(snaps, sc, [bool(find_mentions(s["raw_answer_full"], words, exclude)) for s in snaps])
    target = [s for s, q in pairs if is_core(q) and not is_control(q)]
    branded = [s for s, q in pairs if is_brand_question(q)]
    control = [s for s, q in pairs if is_control(q)]
    return {"round": round_no, **stats(target), "branded": stats(branded), "control": stats(control)}


def is_control(question: dict[str, Any] | None) -> bool:
    """对照题。含品牌名的问句几乎总会提到品牌，看不出变化；另两种问法和主指标不是一回事：标了也不算。"""
    return bool((question or {}).get("is_control")) and is_core(question)


def rate(mentions: list[bool]) -> dict[str, Any]:
    """conclude 要用的三个数：多少条回答、多少条提到、95% 区间。"""
    return {"n": len(mentions), "k": sum(mentions), "ci": wilson(sum(mentions), len(mentions))}


def _group_stats(snaps: list[dict[str, Any]], sc: dict[Any, dict[str, Any]], mentions: list[bool]) -> dict[str, Any]:
    scores = [sc[s["_id"]] for s in snaps if s["_id"] in sc]
    ranks = [s["brand_rank"] for s in snaps if s.get("brand_rank") is not None]
    # 只看真正用来算平均的：没提到品牌的没有说法可核对，怎么打都一样
    ways = {(x.get("claim_mode"), x.get("claim_llm")) for x in scores if x["dimensions"]["mention"]["score"] and not unmeasured(x)}
    return {
        **rate(mentions),
        "avg_total": mean_score([(bool(x["dimensions"]["mention"]["score"]), None if unmeasured(x) else x["total_score"])
                                 for x in scores]),
        "unmeasured": sum(map(unmeasured, scores)),
        "claim_ways": [list(w) for w in sorted(ways, key=str)],
        "mention_rate": round(sum(mentions) / len(snaps), 4) if snaps else None,
        "avg_rank": round(sum(ranks) / len(ranks), 3) if ranks else None,
    }


def _not_comparable(base: dict[str, Any], cur: dict[str, Any]) -> str | None:
    """两轮的综合分为什么不能相减。考试那边（evalset/gate.py）遇到同样的情况也不比。"""
    both = {tuple(w) for g in (base, cur) for w in g["claim_ways"]}
    if len(both) < 2:
        return None
    names = ("抽取说法的方式（GEO_CLAIM_MODE）", "文字类说法有没有交给模型核对（GEO_CLAIM_LLM）")
    what = "、".join(name for name, kinds in zip(names, zip(*both)) if len(set(kinds)) > 1)
    mixed = any(len(g["claim_ways"]) > 1 for g in (base, cur))
    return f"打分方式变过，综合分不能比：{what}，{'同一轮里就不一样' if mixed else '两轮不一样'}"


def source_note(base: tuple[int, list[dict[str, Any]]], cur: tuple[int, list[dict[str, Any]]]) -> str | None:
    """两轮的提问方式不同时的提示：一轮人工录入，一轮自动采集。参数是 (第几轮, 快照)。"""
    by_hand = {no: any(map(is_manual, snaps)) for no, snaps in (base, cur) if snaps}
    if len(set(by_hand.values())) < 2:
        return None
    typed, auto = sorted(by_hand, key=by_hand.get, reverse=True)
    return f"第 {typed} 轮是人工录入，第 {auto} 轮是自动采集，差别可能来自提问方式"


def _moved(base: dict[str, Any], cur: dict[str, Any]) -> bool:
    """两轮的 95% 区间不重叠。"""
    return cur["ci"][0] > base["ci"][1] or cur["ci"][1] < base["ci"][0]


def _delta(base: dict[str, Any], cur: dict[str, Any]) -> float:
    return cur["k"] / cur["n"] - base["k"] / base["n"]


def conclude(base: dict[str, Any], cur: dict[str, Any], control: dict[str, Any] | None) -> dict[str, str]:
    """复测结论，纯计算。base/cur 要有 round、k、n、ci；control 是对照题的 {base, cur}。"""
    if base["round"] == cur["round"]:
        return {"status": "no_base", "text": "只有一轮数据，还没有可以对比的上一轮"}
    if not base["n"] or not cur["n"]:
        return {"status": "no_data", "text": "没有数据：除了对照题，没有两轮都采到回答的问题"}
    if not control:
        return {"status": "no_control", "text": "缺少对照题，不能下结论"}
    if min(g["n"] for g in (base, cur, control["base"], control["cur"])) < MIN_ANSWERS:
        return {"status": "too_few", "text": f"看不出来：回答太少，要看的问题和对照题，前后两轮各要有 {MIN_ANSWERS} 条以上"}
    if not _moved(base, cur):
        return {"status": "unchanged", "text": "没有测出变化：两轮的可能范围有重叠"}
    d, dc = _delta(base, cur), _delta(control["base"], control["cur"])
    way = "上升" if d > 0 else "下降"
    # 对照题通常很少，区间宽，光看不重叠会漏掉平台自己的变化，所以幅度到一半也算同向变化
    if d * dc > 0 and (_moved(control["base"], control["cur"]) or abs(dc) >= abs(d) / 2):
        return {"status": "unchanged", "text": f"没有测出变化：对照题也在{way}，可能是 AI 平台自己变了"}
    return {"status": "changed", "text": (f"有变化：提到品牌的回答从 {percent(base['k'], base['n'])} {way}到 "
                                          f"{percent(cur['k'], cur['n'])}，对照题没有明显跟着{way}")}


def compare_rounds(version: str, platform: str, cur_round: int, base_round: int,
                   *, product_id: str, save: bool = True) -> dict[str, Any]:
    cur_pairs = _round_pairs(version, platform, cur_round, product_id)
    base_pairs = _round_pairs(version, platform, base_round, product_id)
    both = {s["question_id"] for s, _ in cur_pairs} & {s["question_id"] for s, _ in base_pairs}
    common = same_questions(base_pairs, cur_pairs)
    cur = _round_stats([p for p in cur_pairs if p[0]["question_id"] in common], cur_round, product_id)
    base = _round_stats([p for p in base_pairs if p[0]["question_id"] in common], base_round, product_id)

    ids = sorted({s["question_id"] for s, q in cur_pairs if s["question_id"] in common and is_control(q)})
    ctl = {"base": base.pop("control"), "cur": cur.pop("control")}
    control = {**ctl, "questions": len(ids), "question_ids": ids} if ids else None

    def d(key: str):
        a, b = cur[key], base[key]
        return None if (a is None or b is None) else round(a - b, 4)

    reason = _not_comparable(base, cur)
    comp = {
        "version": version, "platform": platform, "product_id": product_id,
        "base_round": base_round, "cur_round": cur_round,
        "rule_version": RULE_VERSION, "metric_scope": "non_brand_questions",
        "delta_total": None if reason else d("avg_total"), "total_reason": reason, "delta_mention": d("mention_rate"), "delta_rank": d("avg_rank"),
        "common_questions": len(common), "rewritten": len(both - common),
        "source_note": source_note((base_round, [s for s, _ in base_pairs]), (cur_round, [s for s, _ in cur_pairs])),
        "base": base, "cur": cur, "control": control, "conclusion": conclude(base, cur, control),
        "review": {"status": "draft", "by": None, "at": None, "note": ""},
        "created_at": datetime.now(timezone.utc),
    }
    if save:
        comp["comparison_id"] = f"cmp-{uuid.uuid4().hex[:8]}"
        col("retest_comparisons").insert_one(dict(comp))  # 传副本：写库会往里加 _id，接口返回时不认
    return comp