"""比较几种检索做法：30 个虚构问题，正确答案排进前 1、前 3、前 5 的各有几个；
另有 18 个资料里没有答案的问题，看会不会硬凑资料出来。

用法（在装了 sentence-transformers 的机器上）：
    python -X utf8 tools/eval_retrieval.py
只用机器上已有的模型。重排模型约 1.1 GB，确定要下载时先设环境变量 HF_HUB_OFFLINE=0。
混合检索比另外两种做法都好，才能设 GEO_RETRIEVAL=hybrid；把结果记进 docs/15 §4.1。
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")  # 要在引入模型库之前设

from geo.rag import embed, hybrid  # noqa: E402
from geo.rag.index import _bm25, _tokens, vector_first  # noqa: E402

TOPS = (1, 3, 5)
DATA = ROOT / "tests" / "data" / "retrieval_eval.json"


def by_words(query: str, texts: list[str], top_k: int) -> list[tuple[float, int]]:
    scores = _bm25(_tokens(query), [_tokens(t) for t in texts])
    return sorted(((s, i) for i, s in enumerate(scores) if s >= 1.0), key=lambda x: -x[0])[:top_k]


def improved(base: list[tuple[int, ...]], new: tuple[int, ...]) -> bool:
    """前 1、前 3、前 5 都不比现在最好的差，而且至少有一项更好。"""
    best = tuple(map(max, zip(*base)))
    return all(n >= b for n, b in zip(new, best)) and new != best


def main() -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    ids, texts = [f["id"] for f in data["facts"]], [f["text"] for f in data["facts"]]
    questions = data["questions"]
    kinds = list(dict.fromkeys(q["kind"] for q in questions))

    def run(name: str, search: Callable[[str, list[str], int], list[tuple[float, int]]]) -> tuple[int, ...]:
        start = time.perf_counter()
        ranks = []
        for q in questions:
            found = [ids[i] for _, i in search(q["q"], texts, max(TOPS))]
            ranks.append(found.index(q["answer"]) + 1 if q["answer"] in found else 99)
        hits = tuple(sum(r <= k for r in ranks) for k in TOPS)
        first = "，".join(f"{k} {sum(r == 1 for r, q in zip(ranks, questions) if q['kind'] == k)}"
                         f"/{sum(q['kind'] == k for q in questions)}" for k in kinds)
        print(f"{name}：" + "，".join(f"前 {k} 命中 {h}/{len(ranks)}" for k, h in zip(TOPS, hits))
              + f"；排第一的按类型：{first}；每次 {(time.perf_counter() - start) / len(ranks) * 1000:.0f} 毫秒"
              + f"；没有答案却给了资料 {sum(bool(search(q, texts, 1)) for q in data['no_answer'])}/{len(data['no_answer'])}")
        return hits

    words = run("只用关键词", by_words)
    try:  # 先确认模型真的能用，否则后面会悄悄退回关键词，量出来的不是向量
        embed.encode(["试一下"])
    except Exception as e:  # noqa: BLE001
        print(f"向量优先、混合检索：没有测到，向量模型用不了（{type(e).__name__}: {e}）\n结论：没有测过，不能设为默认。")
        return 1
    vector = run("先向量后关键词（现在的做法）", vector_first)
    try:
        embed.rerank("试一下", ["试一下"])
    except Exception as e:  # noqa: BLE001
        run("混合检索，不带重排", lambda q, t, k: hybrid.search(q, t, k, rerank=lambda _, picked: [-i for i in range(len(picked))]))
        print(f"混合检索加重排：没有测到，重排模型用不了（{type(e).__name__}: {e}）\n结论：没有测过，不能设为默认。")
        return 1
    both = run("混合检索加重排", hybrid.search)
    if improved([words, vector], both):
        print("结论：比另外两种做法都好，可以设 GEO_RETRIEVAL=hybrid。只有 30 个问题，差一两个可能是碰巧，先看一眼具体问题。")
    else:
        print("结论：没有比现在的做法更好，不能设为默认。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
