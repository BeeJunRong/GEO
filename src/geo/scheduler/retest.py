"""复测（M4）：给两轮回答补打分，再对比。固定节点，非 Agent。docs/09 §2。

网页上先在「监测 › 采集」采一轮，再来对比，由执行进程去做（jobs/worker.py）。
命令行直接调用 run_retest，可以用 do_collect=True 先采一轮（豆包要登录）。
"""
from __future__ import annotations

from typing import Any, Callable

from ..analysis.compare import compare_rounds
from ..pipeline.run import _score_step
from ..utils.snapshots import finished_rounds, next_round


def pick_rounds(version: str, platform: str, baseline: str = "previous", collect_round: int | None = None,
                *, product_id: str) -> tuple[int, int]:
    """(这一轮, 基线轮)。不指定时是最近采完的两轮；明确指定的那一轮，没采完也照做。"""
    rounds = finished_rounds(version, platform, product_id)
    if not (rounds or collect_round):
        raise ValueError("还没有采集数据，或者没有采完，不能复测对比")
    cur = collect_round or rounds[-1]
    before = [r for r in rounds if r < cur] or [cur]
    return cur, before[0] if baseline == "first" else before[-1]


def score_and_compare(version: str, platform: str, cur: int, base: int, *, product_id: str,
                      tick: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """基线轮也补打：规则升版后旧分数不消费，否则对比缺基线。"""
    _score_step(version, platform, product_id, rounds={base, cur}, tick=tick)
    return compare_rounds(version, platform, cur, base, product_id=product_id)


def run_retest(version: str = "formal", platform: str = "doubao",
               baseline: str = "previous", do_collect: bool = False,
               collect_round: int | None = None,
               *, product_id: str) -> dict[str, Any]:
    """在当前进程里做完，返回对比结果。轮次怎么选见 pick_rounds。"""
    if do_collect:
        from ..jobs.worker import collect_now
        collect_round = collect_round or next_round(version, platform, product_id)
        collect_now(version, platform, collect_round=collect_round, product_id=product_id)
        if collect_round not in finished_rounds(version, platform, product_id):
            raise ValueError(f"第 {collect_round} 轮没有采完，先不对比")
    cur, base = pick_rounds(version, platform, baseline, collect_round, product_id=product_id)
    return score_and_compare(version, platform, cur, base, product_id=product_id)
