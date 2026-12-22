"""考试计分：标准答案和系统答案逐题比，算出五个考点的分数。纯计算，不连数据库和网络。

答案格式见 docs/26（K2）。系统没有测到的字段写 "unavailable"，按答错算，另外数出来。
"""
from __future__ import annotations

import random
from collections import defaultdict
from typing import Any

from ..utils.stats import wilson

POINTS = {"mention": "提及", "recommend": "推荐", "rank": "位次", "fact_extract": "事实抽取", "fact_verdict": "事实判定"}
UNAVAILABLE = "unavailable"
NEED_MODEL = ("rank", "fact_extract")  # 不用模型就没法作答的考点

SEED = 20261222
RESAMPLES = 2000

K2 = dict[str, Any]


def not_measured(name: str, point: dict[str, Any], llm: str | None) -> bool:
    """这个考点是不是没有测到：没用模型，或者一题都没答出来。显示时不能写成 0 分。"""
    n = point.get("items") or {}
    return llm == "off" and name in NEED_MODEL or bool(n.get("unavailable")) and not n.get("right", 0) + n.get("wrong", 0)


def pair_spans(gold: list[K2], system: list[K2]) -> dict[int, int]:
    """说法一对一配对，返回 {标准答案序号: 系统答案序号}。较短的一段有超过一半落在另一段里，才算同一条。

    系统常把整句划下来，所以按较短的一段算；一对一保证一整句最多抵一条说法。
    """
    options: dict[int, list[tuple[float, int]]] = {}
    for i, g in enumerate(gold):
        for j, s in enumerate(system):
            inter = min(g["end"], s["end"]) - max(g["start"], s["start"])
            shorter = min(g["end"] - g["start"], s["end"] - s["start"])
            if inter * 2 > shorter:
                union = max(g["end"], s["end"]) - min(g["start"], s["start"])
                options.setdefault(i, []).append((-inter / union, j))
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
    return {i: j for j, i in sorted(owner.items(), key=lambda x: x[1])}


def _interval(rows: list[tuple[str, int, int]]) -> list[float] | None:
    """以问题为单位重抽样的 95% 区间。同一个问题的回答彼此相似，不能当成独立样本。"""
    by_group: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for group, k, n in rows:
        by_group[group][0] += k
        by_group[group][1] += n
    groups = [by_group[g] for g in sorted(by_group) if by_group[g][1]]
    if len(groups) < 2:
        return None
    k, n = (sum(g[x] for g in groups) for x in (0, 1))
    if k in (0, n):  # 全对或全错时重抽样的宽度是 0，会被误读成「完全确定」，改按问题数算
        ci = wilson(len(groups) if k else 0, len(groups))
        return [round(x, 4) for x in ci]
    rng = random.Random(SEED)
    est = []
    for _ in range(RESAMPLES):
        pick = rng.choices(groups, k=len(groups))
        est.append(sum(g[0] for g in pick) / sum(g[1] for g in pick))
    est.sort()
    return [round(est[int(0.025 * RESAMPLES)], 4), round(est[int(0.975 * RESAMPLES) - 1], 4)]


def _rate(rows: list[tuple[str, int, int]]) -> dict[str, Any]:
    k, n = sum(r[1] for r in rows), sum(r[2] for r in rows)
    return {"value": round(k / n, 4) if n else None, "k": k, "n": n, "ci": _interval(rows)}


def score_exam(items: list[dict[str, Any]], golds: dict[str, K2], outputs: dict[str, K2]) -> dict[str, Any]:
    """items 要有 item_id 和 group；golds、outputs 按 item_id 取。

    返回 points（五个考点）、time_sensitive（会过期的说法，单独算）、status（每题每考点：
    right / wrong / unavailable，不考这一项时为 None；claims 是每条说法判得对不对，1 对 0 不对 - 不计分）。
    """
    rows: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    status: dict[str, dict[str, str | None]] = {}
    false_positive = false_negative = unjudged = 0

    for it in items:
        group, gold, out = it["group"], golds[it["item_id"]], outputs[it["item_id"]]
        st: dict[str, str | None] = dict.fromkeys([*POINTS, "time_sensitive", "claims"])
        status[it["item_id"]] = st

        def mark(point: str, ok: bool, measured: bool = True) -> None:
            st[point] = "unavailable" if not measured else "right" if ok else "wrong"

        def add(name: str, k: int, n: int) -> None:
            rows[name].append((group, k, n))

        # 提及
        ok = out["mentioned"] == gold["mentioned"]
        mark("mention", ok, out["mentioned"] != UNAVAILABLE)
        add("mention", ok, 1)
        false_positive += out["mentioned"] is True and not gold["mentioned"]
        false_negative += out["mentioned"] is False and gold["mentioned"]

        # 推荐、位次：标准答案是「没提到」时没有可比的，不计入，免得白送分
        skip = gold.get("skip", ())  # 两个 AI 说不拢的，没有标准答案
        if gold["mentioned"]:
            for point in ("recommend", "rank"):
                if point in skip:
                    continue
                ok = out[point] == gold[point] and out["mentioned"] is True  # 没认出品牌时位次也是空，不能算答对
                mark(point, ok, out[point] != UNAVAILABLE)
                add(point, ok, 1)
        if "recommend" not in skip:
            both = out["recommend"] == gold["recommend"] == "recommend"
            add("recommend.precision", both, out["recommend"] == "recommend")
            add("recommend.recall", both, gold["recommend"] == "recommend")

        if gold["facts"] is None:  # 说法还没有标准答案，后两项不考
            continue

        # 事实抽取
        measured = out["facts"] != UNAVAILABLE
        sys_facts = out["facts"] if measured else []
        gold_facts = gold["facts"]
        pairs = pair_spans(gold_facts, sys_facts)
        disputed = {i for i, f in enumerate(gold_facts) if f.get("disputed")}
        timed = {i for i, f in enumerate(gold_facts) if f["time_sensitive"]} - disputed
        main = [i for i in range(len(gold_facts)) if i not in timed | disputed]
        aside = {pairs[i] for i in (timed | disputed) & pairs.keys()}  # 系统答案里不进主分数的
        extracted = measured and not out.get("facts_given")
        found = sum(i in pairs for i in main) if extracted else 0
        n_sys = len(sys_facts) - len(aside) if extracted else 0
        add("fact_extract", 2 * found, len(main) + n_sys)
        add("fact_extract.precision", found, n_sys)
        add("fact_extract.recall", found, len(main))
        if gold["mentioned"] or sys_facts:
            mark("fact_extract", found == len(main) == n_sys, extracted)

        # 事实判定：没抽到的说法也就没有结论，按答错算，免得少抽反而分高
        judged = [i in pairs and sys_facts[pairs[i]]["verdict"] == f["verdict"] for i, f in enumerate(gold_facts)]
        st["claims"] = "".join("-" if i in disputed else "01"[ok] for i, ok in enumerate(judged)) or None
        for point, idx in (("fact_verdict", main), ("time_sensitive", sorted(timed))):
            if not idx:
                continue
            right = sum(judged[i] for i in idx)
            add(point, right, len(idx))
            mark(point, right == len(idx), measured)
        unjudged += sum(i not in pairs for i in main)

        gold_con = [i for i in main if gold_facts[i]["verdict"] == "contradicted"]
        hit = [i for i in gold_con if i in pairs and sys_facts[pairs[i]]["verdict"] == "contradicted"]
        sys_con = sum(f["verdict"] == "contradicted" for j, f in enumerate(sys_facts) if j not in aside)
        add("contradicted.precision", len(hit), sys_con)
        add("contradicted.recall", len(hit), len(gold_con))
        typed = [i for i in hit if gold_facts[i]["error_type"]]  # 两个 AI 都说矛盾、但类型说不拢的，不比类型
        add("error_type", sum(sys_facts[pairs[i]]["error_type"] == gold_facts[i]["error_type"] for i in typed), len(typed))

    def point(name: str) -> dict[str, Any]:
        seen = [s[name] for s in status.values()]
        return {**_rate(rows[name]), "items": {k: seen.count(k) for k in ("right", "wrong", "unavailable")}}

    points = {name: point(name) for name in POINTS}
    points["mention"].update(false_positive=false_positive, false_negative=false_negative)
    for name in ("recommend", "fact_extract"):
        points[name].update(precision=_rate(rows[f"{name}.precision"]), recall=_rate(rows[f"{name}.recall"]))
    points["fact_verdict"].update(
        unjudged=unjudged, error_type=_rate(rows["error_type"]),
        contradicted={"precision": _rate(rows["contradicted.precision"]), "recall": _rate(rows["contradicted.recall"])})
    return {"n_items": len(items), "n_groups": len({it["group"] for it in items}),
            "points": points, "time_sensitive": point("time_sensitive"), "status": status}
