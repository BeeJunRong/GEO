"""两份标注有多一致：各考点的一致率和 Cohen's κ。纯计算，不连数据库。"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .metrics import POINTS, pair_spans

REPEAT_LIMIT = 0.8  # 同一个人重标，有考点一致率低于它，这批标注就不能拿来打分


def pair_claims(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> list[tuple[dict, dict]]:
    """说法一对一配对，和考试计分用同一种配法。"""
    return [(a[i], b[j]) for i, j in sorted(pair_spans(a, b).items())]


def same_answer(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """整题是否一致。有一边还没标说法时，只比前三项。"""
    if any(a[k] != b[k] for k in ("mentioned", "recommend", "rank")):
        return False
    if a["facts"] is None or b["facts"] is None:
        return True
    pairs = pair_claims(a["facts"], b["facts"])
    return len(pairs) == len(a["facts"]) == len(b["facts"]) and all(x["verdict"] == y["verdict"] for x, y in pairs)


def agreed(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any] | None:
    """两个 AI 都这么标的部分，作为 AI 答案；有没有提到品牌都说不拢时没有答案。

    说不拢的不猜：推荐、位次写进 skip，说法标 disputed，考试时都不计分。
    """
    if a["mentioned"] != b["mentioned"]:
        return None
    pairs = pair_claims(a["facts"], b["facts"])
    both = {id(f) for pair in pairs for f in pair}
    facts = [{**x, "disputed": x["verdict"] != y["verdict"], "time_sensitive": x["time_sensitive"] or y["time_sensitive"],
              "error_type": x["error_type"] if x["error_type"] == y["error_type"] else None} for x, y in pairs]
    facts += [{**f, "disputed": True} for f in a["facts"] + b["facts"] if id(f) not in both]
    return {**a, "facts": sorted(facts, key=lambda f: f["start"]),
            "skip": [k for k in ("recommend", "rank") if a[k] != b[k]]}


def unsteady(rows: list[dict[str, Any]]) -> list[str]:
    """同一个人重标时，前后不够一致的考点，写成给人看的话。rows 是 store.consistency 的结果。"""
    return [f"{r['a']['name']} 重标 {r['n']} 题，{name}前后一致的只有 {r[p]['rate']:.1%}（{r[p]['agree']}/{r[p]['n']}），"
            f"不到 {REPEAT_LIMIT:.0%}，这批标注不能拿来打分"
            for r in rows if r["kind"] == "repeat" for p, name in POINTS.items()
            if r[p]["rate"] is not None and r[p]["rate"] < REPEAT_LIMIT]


def _point(pairs: list[tuple[Any, Any]]) -> dict[str, Any]:
    n, agree = len(pairs), sum(x == y for x, y in pairs)
    if not n:
        return {"n": 0, "agree": 0, "rate": None, "kappa": None}
    left, right = Counter(x for x, _ in pairs), Counter(y for _, y in pairs)
    by_chance = sum(left[c] * right[c] for c in left) / n ** 2
    # 两边从头到尾只用了同一个答案时是 0/0，κ 没有意义
    kappa = round((agree / n - by_chance) / (1 - by_chance), 4) if by_chance < 1 else None
    return {"n": n, "agree": agree, "rate": round(agree / n, 4), "kappa": kappa}


def agreement(labels_a: list[dict[str, Any]], labels_b: list[dict[str, Any]]) -> dict[str, Any]:
    """两组标注记录（K3，每题一条）按题号配对来比。跳过的不算。"""
    a, b = ({x["item_id"]: x["answer"] for x in labels if not x["skipped"]} for labels in (labels_a, labels_b))
    both = [(a[i], b[i]) for i in sorted(a.keys() & b.keys())]
    # 有一边说没提到，推荐和位次就没得比；这种分歧已经算在「提及」里
    named = [(x, y) for x, y in both if x["mentioned"] and y["mentioned"]]
    marked = [(x["facts"], y["facts"]) for x, y in both if x["facts"] is not None and y["facts"] is not None]
    paired = [pair_claims(x, y) for x, y in marked]
    found_by_both = sum(map(len, paired))
    found = sum(len(x) + len(y) for x, y in marked) - found_by_both
    return {
        "n": len(both),
        "mention": _point([(x["mentioned"], y["mentioned"]) for x, y in both]),
        "recommend": _point([(x["recommend"], y["recommend"]) for x, y in named]),
        "rank": _point([(x["rank"], y["rank"]) for x, y in named]),
        # 没有「两边都认为不是说法」的数目，算不了 κ
        "fact_extract": {"n": found, "agree": found_by_both, "rate": round(found_by_both / found, 4) if found else None,
                         "kappa": None},
        "fact_verdict": _point([(x["verdict"], y["verdict"]) for ps in paired for x, y in ps]),
    }
