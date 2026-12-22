"""上线检查：和上一次放行的成绩比，变差了就不许上线。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .metrics import POINTS

SEALED_LIMIT = 2  # 封存份任何一个考点多错这么多题，就不许上线

_NAMES = {**POINTS, "time_sensitive": "会过期的说法"}


@dataclass
class GateResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def check_release(current: dict[str, Any], previous: dict[str, Any] | None,
                  override_reason: str | None = None) -> GateResult:
    """previous 为 None 表示第一次考。写了理由可以放行，但问题仍然列在 reasons 里。"""
    problems = _problems(current, previous)
    reason = (override_reason or "").strip()
    if problems and reason:
        return GateResult(True, [*problems, f"负责人放行，理由：{reason}"])
    return GateResult(not problems, problems)


def _problems(current: dict[str, Any], previous: dict[str, Any] | None) -> list[str]:
    if not current["n_items"]:
        return ["一条题都没有，不能算通过"]
    if previous is None:
        return []
    if (current["set"], current["llm"]) != (previous["set"], previous["llm"]):
        return ["两次考的不是同一种题，或者一次用了模型、一次没用，不能比"]
    if current["set"] == "hard":
        return _hard_problems(current["status"], previous["status"])
    if current["set"] == "sealed":
        return _sealed_problems(current, previous)
    return []  # 练习份只用来找错题，不拦


def _hard_problems(now: dict[str, dict], before: dict[str, dict]) -> list[str]:
    out = []
    for item_id, old in before.items():
        if item_id not in now:
            out.append(f"{item_id}：上次有这道题，这次没有")
            continue
        out += [f"{item_id}：{_NAMES[p]}原来答对，现在{'没有测到' if now[item_id][p] == 'unavailable' else '答错了'}"
                for p, s in old.items() if s == "right" and now[item_id][p] != "right"]
    return out


def _sealed_problems(current: dict[str, Any], previous: dict[str, Any]) -> list[str]:
    if current["items_sha256"] != previous["items_sha256"]:
        return ["封存份的题换过，和上次不能直接比。先用线上的版本把新的封存份考一遍并保存"]
    out = []
    for p, m in current["points"].items():
        bad = [sum(x["items"][k] for k in ("wrong", "unavailable")) for x in (m, previous["points"][p])]
        if bad[0] - bad[1] >= SEALED_LIMIT:
            out.append(f"封存份的{_NAMES[p]}比上次多错 {bad[0] - bad[1]} 题（{bad[1]} → {bad[0]}）")
    return out
