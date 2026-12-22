"""两份标注有多一致：各考点的一致率和 Cohen's κ。纯计算，不连数据库。"""
from __future__ import annotations

from collections import Counter
from typing import Any

POINTS = ("mention", "recommend", "rank", "fact_extract", "fact_verdict")


def pair_claims(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> list[tuple[dict, dict]]:
    """说法一对一配对：较短的一段有超过一半落在另一段里，才算同一条。

    能配几对就配几对，重叠多的先挑。和考试计分的 metrics.pair_spans 是同一种配法，改一处要改两处。
    """
    options: dict[int, list[tuple[float, int]]] = {}
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            common = min(x["end"], y["end"]) - max(x["start"], y["start"])
            if common * 2 > min(x["end"] - x["start"], y["end"] - y["start"]):
                union = max(x["end"], y["end"]) - min(x["start"], y["start"])
                options.setdefault(i, []).append((-common / union, j))
    owner: dict[int, int] = {}

    def place(i: int, tried: set[int]) -> bool:
        choices = [j for _, j in sorted(options[i]) if j not in tried]
        for j in choices:
            if j not in owner:
                owner[j] = i
                return True
        for j in choices:  # 都被占了，就请占着的那条挪到别处
            tried.add(j)
            if place(owner[j], tried):
                owner[j] = i
                return True
        return False

    for i in sorted(options, key=lambda i: min(options[i])):
        place(i, set())
    return [(a[i], b[j]) for i, j in sorted((i, j) for j, i in owner.items())]


def same_answer(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """整题是否一致。有一边还没标说法时，只比前三项。"""
    if any(a[k] != b[k] for k in ("mentioned", "recommend", "rank")):
        return False
    if a["facts"] is None or b["facts"] is None:
        return True
    pairs = pair_claims(a["facts"], b["facts"])
    return len(pairs) == len(a["facts"]) == len(b["facts"]) and all(x["verdict"] == y["verdict"] for x, y in pairs)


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
