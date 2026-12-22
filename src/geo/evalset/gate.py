"""上线检查：和上一次放行的成绩比，变差了就不许上线。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .agreement import unsteady
from .metrics import NEED_MODEL, POINTS

NO_SERVICE_LIMIT = 0.05  # 超过这么多的题碰到模型服务连不上或超时，成绩就不算数
NO_RESULT_LIMIT = 0.2  # 模型有回应，但这么多的题给不出能用的结果，说明模型没配好，成绩也不算数
SEALED_LIMIT = 2  # 封存份任何一个考点多错这么多题，就不许上线


@dataclass
class GateResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def right_ones(status: dict[str, Any]) -> list[str | int]:
    """这题答对了哪些：考点名，或第几条说法。说法按条算，不然一题里有一条判错，其余的再判错就看不出来。"""
    whole = [p for p in POINTS if p != "fact_verdict" and status.get(p) == "right"]
    return whole + [i for i, ok in enumerate(status.get("claims") or "", 1) if ok == "1"]


def check_release(current: dict[str, Any], previous: dict[str, Any] | None,
                  override_reason: str | None = None) -> GateResult:
    """previous 为 None 表示第一次考。写了理由可以放行，但问题仍然列在 reasons 里。"""
    problems = unsteady((current.get("label_source") or {}).get("agreement") or []) + _problems(current, previous)
    reason = (override_reason or "").strip()
    if problems and reason:
        return GateResult(True, [*problems, f"负责人放行，理由：{reason}"])
    return GateResult(not problems, problems)


def _problems(current: dict[str, Any], previous: dict[str, Any] | None) -> list[str]:
    if not current["n_items"]:
        return ["一条题都没有，不能算通过"]
    failed = current.get("no_service") or 0
    if failed > current["n_items"] * NO_SERVICE_LIMIT:
        return [f"有 {failed} 题碰到模型服务连不上或超时，这次的成绩不算数，等服务正常了重考"]
    if current["llm"] == "on":
        for p, m in current["points"].items():
            n, total = m["items"]["unavailable"], sum(m["items"].values())
            if p in NEED_MODEL and n > total * NO_RESULT_LIMIT:
                return [f"{POINTS[p]}有 {n} 题没有测到（共 {total} 题），多半是模型给的内容不能用，"
                        "这次的成绩不算数。先查模型配置，再重考"]
    if previous is None:
        return []
    if (current["set"], current["llm"]) != (previous["set"], previous["llm"]):
        return ["两次考的不是同一种题，或者一次用了模型、一次没用，不能比"]
    if current.get("claim_mode") != previous.get("claim_mode"):
        return ["两次抽取说法的方式不同，不能比"]
    if current.get("claim_llm") != previous.get("claim_llm"):
        return ["文字类说法一次交给模型对照、一次没有（环境变量 GEO_CLAIM_LLM），不能比"]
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
        new = now[item_id]
        for x in right_ones(old):
            if x not in right_ones(new):
                out.append(f"{item_id}：事实判定第 {x} 条说法原来判对，现在没判对" if isinstance(x, int) else
                           f"{item_id}：{POINTS[x]}原来答对，现在{'没有测到' if new[x] == 'unavailable' else '答错了'}")
    return out


def _sealed_problems(current: dict[str, Any], previous: dict[str, Any]) -> list[str]:
    if current["items_sha256"] != previous["items_sha256"]:
        return ["封存份的题换过，和上次不能直接比。先用线上的版本把新的封存份考一遍，"
                "加上 --save 和 --override \"换题，重考线上版本\"，再考这个版本"]
    out = []
    for p, m in current["points"].items():
        old = previous["points"][p]
        bad = [sum(x["items"][k] for k in ("wrong", "unavailable")) for x in (m, old)]
        if bad[0] - bad[1] >= SEALED_LIMIT:
            out.append(f"封存份的{POINTS[p]}比上次多错 {bad[0] - bad[1]} 题（{bad[1]} → {bad[0]}）")
        # 原来就错的题里再多错几条说法，错题数不变，只能从分数上看出来
        elif old["ci"] and m["value"] is not None and m["value"] < old["ci"][0]:
            out.append(f"封存份的{POINTS[p]}从 {old['value']:.1%} 掉到 {m['value']:.1%}，"
                       f"超出了上次的误差范围（最低 {old['ci'][0]:.1%}）")
    return out
