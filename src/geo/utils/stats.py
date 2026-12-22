"""统计函数：纯计算，不连数据库和网络。"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """比例 k/n 的 95% Wilson 区间；没有样本时返回 None。"""
    if n <= 0:
        return None
    p = k / n
    mid = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    d = 1 + z * z / n
    return max(0.0, (mid - half) / d), min(1.0, (mid + half) / d)


def percent(k: int, n: int) -> str:
    """取整的百分比。取整后变成 0% 或 100% 而实际不是的，留一位小数：249/250 不能写成 100%。

    四舍五入，算法和前端 api.ts 的 percent 一样：两边不同，客户会在列表和报表里看到两个数。
    """
    whole = (200 * k + n) // (2 * n)
    if whole in (0, 100) and 0 < k < n:
        return f"{(2000 * k + n) // (2 * n) / 10:.1f}%"
    return f"{whole}%"


def per_hundred(ci: tuple[float, float]) -> tuple[int, int]:
    """区间换成「100 次里大约几次到几次」。抽样得来的数不写成绝对的 0 次或 100 次。"""
    return min(99, round(ci[0] * 100)), max(1, round(ci[1] * 100))


def tally(hits: Iterable[tuple[Any, bool]]) -> dict[str, int]:
    """[(问题编号, 是否提到)] 汇总：按回答数 k/n，按问题数 k_q/n_q，另给重复次数和前后不一致的问题数。"""
    by_q: dict[Any, list[bool]] = {}
    for qid, hit in hits:
        by_q.setdefault(qid, []).append(hit)
    times = [len(v) for v in by_q.values()]
    return {
        "k": sum(sum(v) for v in by_q.values()), "n": sum(times),
        "k_q": sum(any(v) for v in by_q.values()), "n_q": len(by_q),
        "min_rep": min(times, default=0), "max_rep": max(times, default=0),
        "unstable": sum(any(v) and not all(v) for v in by_q.values()),
    }


def mean_score(answers: Sequence[tuple[bool, float | None]]) -> float | None:
    """[(提没提到品牌, 得分)] 的平均。没提到是 0 分；提到了但没测到的得分是 None。

    没测到的都是提到品牌的回答。直接去掉会让没提到的占比变大、平均被拉低，所以先算测到的平均，再乘提及率。
    """
    if not answers:
        return None
    hits = [v for mentioned, v in answers if mentioned]
    known = [v for v in hits if v is not None]
    if hits and not known:
        return None
    return round(sum(known) / len(known) * len(hits) / len(answers), 4) if hits else 0.0


def ppi_rate(model_all: Sequence[int], model_labeled: Sequence[int],
             human_labeled: Sequence[int], z: float = 1.96) -> dict[str, Any]:
    """用少量人工标注校正模型判出的比例：全部回答的模型比例 +（已标部分的人工比例 − 模型比例）。

    model_all 含已标注的那部分。前提（Chen 等，ICML 2026 第 2.1 节；Lee 等，ICML 2026 表 2 第 iii 行）：
    已标部分是从 model_all 里随机抽的，抽中与否和答案无关；换了品牌或轮次的标注不能拿来用。
    已标部分同时在 model_all 里，所以这个式子就是 Chen 等 (8) 式取 λ = 未标数/总数，方差按那个 λ 算。
    人工和模型的四种组合各加 0.5 条再算方差：抽检全对时，区间不会缩得过窄。
    """
    total, m = len(model_all), len(model_labeled)
    if m != len(human_labeled) or m > total:
        raise ValueError("人工标注和模型结果的条数对不上")
    raw = sum(map(bool, model_all)) / total if total else None
    if not m:
        return {"raw": raw, "corrected": None, "ci": None, "n_labeled": 0}
    pairs = [(bool(h), bool(p)) for h, p in zip(human_labeled, model_labeled)]
    est = min(1.0, max(0.0, raw + sum(h - p for h, p in pairs) / m))

    rest = total - m
    lam = rest / total
    cells = {(h, p): pairs.count((h, p)) + 0.5 for h in (False, True) for p in (False, True)}
    size = m + 2
    mean = sum(c * (h - lam * p) for (h, p), c in cells.items()) / size
    var = sum(c * (h - lam * p - mean) ** 2 for (h, p), c in cells.items()) / size ** 2
    if rest:
        p_rest = (sum(map(bool, model_all)) - sum(p for _, p in pairs) + 0.5) / (rest + 1)
        var += lam ** 2 * p_rest * (1 - p_rest) / rest
    half = z * math.sqrt(var)
    return {"raw": raw, "corrected": est, "ci": (max(0.0, est - half), min(1.0, est + half)), "n_labeled": m}


def ppi_helps(model_labeled: Sequence[int], human_labeled: Sequence[int]) -> bool:
    """校正后是否比只看人工标注更准。

    按 ppi_rate 的方差公式，条件是 Cov(人工, 模型) > Var(模型)/2，也就是模型判「是」和判「否」的两组里，
    人工比例要相差一半以上。达不到时，模型带来的误差比它省下的抽样误差还大。
    """
    yes = [bool(h) for h, p in zip(human_labeled, model_labeled) if p]
    no = [bool(h) for h, p in zip(human_labeled, model_labeled) if not p]
    return bool(yes and no) and sum(yes) / len(yes) - sum(no) / len(no) > 0.5
