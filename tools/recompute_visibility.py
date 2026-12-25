#!/usr/bin/env python3
"""独立复算品牌提及率：按题干是否含品牌名分层，给出 95% 区间。

用法：
    python -I tools/recompute_visibility.py 回答.jsonl 品牌名 [别名 ...] [--exclude 剔除词 ...]

输入每行一个 JSON，至少含 questionId、questionText、engine、answerText；strategy 是问法，没有就当自然原题。
只用标准库，不引用 src/ 里的任何代码：它的用途就是核对系统算得对不对，两边必须各写各的。
CI 用 tests/data/visibility_synthetic.jsonl（虚构品牌）对账，见 tests/test_recompute.py。
"""
import argparse
import json
import math
import random
from collections import defaultdict


LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def mentioned(text, names, exclude=()):
    """品牌是否出现；落在剔除词内部的那一处不算。"""
    text = text or ""
    return any(_at(text, i, name) and not any(_covered(text, i, i + len(name), x) for x in exclude if x)
               for name in names if name for i in range(len(text)))


def _at(text, i, word):
    """word 是不是从第 i 个字开始。

    英文写法超过三个字母时不分大小写；大小写不一样的，前后不能还连着字母（estimate 里的 mate 不算 Mate）。
    """
    part = text[i:i + len(word)]
    if part == word:
        return True
    if sum(c in LETTERS for c in word) <= 3 or len(part) < len(word) or not all(map(_same, part, word)):
        return False
    return not (i and text[i - 1] in LETTERS) and text[i + len(word):i + len(word) + 1] not in LETTERS


def _same(a, b):
    return a == b or a in LETTERS and b in LETTERS and a.lower() == b.lower()


def _covered(text, start, end, word):
    """text[start:end] 是否整段落在某一处 word 里面。"""
    return any(_at(text, i, word) for i in range(max(0, end - len(word)), start + 1))


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    a = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - a) / d), min(1.0, (c + a) / d)


def cluster_bootstrap(groups, times=5000, seed=20261219):
    """以问题为单位有放回抽样。groups: {questionId: [0/1, ...]}。"""
    rng = random.Random(seed)
    keys = sorted(groups)
    if not keys:
        return None
    est = []
    for _ in range(times):
        pick = [groups[rng.choice(keys)] for _ in keys]
        est.append(sum(map(sum, pick)) / sum(map(len, pick)))
    est.sort()
    return est[int(0.025 * times)], est[int(0.975 * times) - 1]


def summarize(rows, names, exclude=(), times=5000):
    """一组回答的统计：k/n 按回答数，k_q/n_q 按问题数。"""
    groups = defaultdict(list)
    for r in rows:
        groups[r["questionId"]].append(int(mentioned(r.get("answerText"), names, exclude)))
    k, n = sum(map(sum, groups.values())), len(rows)
    k_q, n_q = sum(any(g) for g in groups.values()), len(groups)
    return {"k": k, "n": n, "ci": wilson(k, n), "k_q": k_q, "n_q": n_q, "ci_q": wilson(k_q, n_q),
            "boot": cluster_bootstrap(groups, times)}


def split(rows, names, exclude=()):
    """(题干不含品牌名的自然原题, 题干含品牌名)。消费者场景和结构化提问两边都不算，见 others。"""
    out = ([], [])
    for r in rows:
        branded = mentioned(r.get("questionText"), names, exclude)
        if branded or _strategy(r) == "natural":
            out[branded].append(r)
    return out


def _strategy(r):
    """以前导出的文件没有这一项，那时都是自然原题。"""
    return r.get("strategy") or "natural"


def others(rows, names, exclude=()):
    """题干不含品牌名、又不是自然原题的，按问法分开。"""
    out = defaultdict(list)
    for r in rows:
        if _strategy(r) != "natural" and not mentioned(r.get("questionText"), names, exclude):
            out[_strategy(r)].append(r)
    return out


def load_rows(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _show(label, rows, names, exclude):
    if not rows:
        print(f"{label}：无样本")
        return
    s = summarize(rows, names, exclude)
    pct = lambda ci: f"[{ci[0]:.1%}, {ci[1]:.1%}]"  # noqa: E731
    print(f"{label}：{s['k']}/{s['n']} = {s['k'] / s['n']:.1%}  Wilson {pct(s['ci'])}  按问题聚类 {pct(s['boot'])}"
          f"  有提及的问题 {s['k_q']}/{s['n_q']} {pct(s['ci_q'])}")


def main():
    ap = argparse.ArgumentParser(description="独立复算品牌提及率")
    ap.add_argument("path", help="回答 JSONL")
    ap.add_argument("names", nargs="+", help="品牌名和别名")
    ap.add_argument("--exclude", nargs="*", default=[], help="剔除词")
    a = ap.parse_args()
    rows = load_rows(a.path)
    free, branded = split(rows, a.names, a.exclude)
    print(f"总回答 {len(rows)}；品牌词 {'、'.join(a.names)}；剔除词 {'、'.join(a.exclude) or '无'}")
    _show("题干不含品牌名（自然提及）", free, a.names, a.exclude)
    _show("题干含品牌名", branded, a.names, a.exclude)
    for key, group in sorted(others(rows, a.names, a.exclude).items()):
        _show({"scenario": "消费者场景", "structured": "结构化提问"}.get(key, key), group, a.names, a.exclude)
    for e in sorted({r.get("engine") or "-" for r in free}):
        _show(f"  自然提及 · {e}", [r for r in free if (r.get("engine") or "-") == e], a.names, a.exclude)
    print("Wilson 把每条回答当独立样本；聚类区间以问题为单位重抽样。命中很少时聚类区间偏窄，以 Wilson 和按问题数的一列为准。")


if __name__ == "__main__":
    main()
