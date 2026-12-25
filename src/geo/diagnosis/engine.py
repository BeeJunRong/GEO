"""缺口诊断引擎（M2）：纯规则，非模型。docs/07。为什么没被引用由 cause.py 另外查，这里只标「还没有查」。

三类缺口：visibility（提及/位次/说法偏负面）、fact_support（答案断言 vs 事实库）、coverage（知识库覆盖）。
每条缺口带 evidence（snapshot/fact 引用）；每次诊断单独存一份，不删以前的。
仅消费该平台对应通道、scoring_eligible 且非示例的快照。
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from ..collector.platforms import channel_of
from ..db import col
from ..facts.store import usable_facts
from ..facts.triples import in_force
from ..runs.trace import finish_diagnose_run, format_exc, start_diagnose_run
from ..scoring.claims import to_day
from ..utils.product_match import product_name
from ..utils.snapshots import latest_round, round_filter, valid_snapshots

RANK_THRESHOLD = 3
_NUM_CLAIM = re.compile(r"\d+(?:\.\d+)?(?:元|万|亿|mm|mAh|fps|Hz|W|GB|TB|英寸)?")
_NUM_PLAIN = re.compile(r"\d+(?:\.\d+)?")


def _fact_numbers(facts: list[dict[str, Any]]) -> set[str]:
    s: set[str] = set()
    for f in facts:
        s |= set(_NUM_PLAIN.findall(f.get("fact", "")))
    return s


def _gap(qid: str, gap_type: str, severity: str, evidence: str,
         snapshot_id: Any = None, missing_fact_ids: list[str] | None = None) -> dict[str, Any]:
    return {
        "question_id": qid,
        "gap_type": gap_type,
        "severity": severity,
        "evidence": evidence,
        "snapshot_id": snapshot_id,
        "missing_fact_ids": missing_fact_ids or [],
        "cause": {"stage": "unknown", "reason": "not_checked", "evidence": []},
    }


def run_diagnosis(version: str, platform: str, entity: str | None = None, *, product_id: str, collect_round: int | None = None, special: bool = False) -> dict[str, Any]:
    """诊断一次，并记下是这个品牌的第几次。网页和命令行都用它。不指定哪一轮就看最新的。special 是负责人确认后的专项诊断。"""
    entity = entity or product_name(product_id)
    run = start_diagnose_run(product_id, version, platform, entity, special)
    ids = {k: run[k] for k in ("diagnose_run_id", "diagnose_number")}
    try:
        result = diagnose(version, platform, entity, product_id=product_id, collect_round=collect_round, **ids)
    except Exception as exc:  # noqa: BLE001
        finish_diagnose_run(ids["diagnose_run_id"], {}, error=format_exc(exc))
        raise
    finish_diagnose_run(ids["diagnose_run_id"], result)
    return {**ids, **result}


def diagnose(version: str = "formal", platform: str = "doubao",
             entity: str | None = None, *, product_id: str,
             diagnose_run_id: str | None = None,
             diagnose_number: int | None = None,
             collect_round: int | None = None) -> dict[str, Any]:
    """只诊断一轮采集的回答；不指定时取最新一轮。entity 缺省取产品名。"""
    entity = entity or product_name(product_id)
    collect_round = collect_round or latest_round(version, platform, product_id) or 1
    snaps = [s for s, _ in valid_snapshots({
        "question_set_version": version, "platform": platform,
        "collect_round": round_filter(collect_round), "collect_path": channel_of(platform), "scoring_eligible": True, "is_sample": {"$ne": True},
        "product_id": product_id,
    })]
    # 和打分一样：按产品编号取事实（改过名的品牌，事实里存的还是旧名），有效期看回答采集的那天
    known = usable_facts(product_id, expired=True)
    facts = [f for f in known if in_force(f)]

    by_question: dict[str, list[dict[str, Any]]] = {}
    for s in snaps:
        by_question.setdefault(s["question_id"], []).append(s)

    gaps: list[dict[str, Any]] = []
    for qid, group in by_question.items():  # 同一问句问了多次，合并成一条缺口
        n = len(group)
        times = f"（{n} 次回答中 {{}} 次）" if n > 1 else ""
        hit = [s for s in group if s.get("mentions_brand")]
        miss = [s for s in group if not s.get("mentions_brand")]
        # visibility
        if miss:
            sev = "med" if hit else "high"  # 有时提到、有时没提到，比完全没提到轻
            gaps.append(_gap(qid, "visibility", sev,
                             f"没有提到品牌{times.format(len(miss))}", miss[0]["_id"]))
        low = [s for s in hit if s.get("brand_rank") is not None and s["brand_rank"] > RANK_THRESHOLD]
        if low:
            gaps.append(_gap(qid, "visibility", "med",
                             f"品牌排在第 {low[0]['brand_rank']} 位，太靠后{times.format(len(low))}", low[0]["_id"]))
        neg = [s for s in hit if s.get("recommend") == "negative"]  # 打分时写回快照的；没打过分的不下结论
        if neg:
            gaps.append(_gap(qid, "visibility", "high",
                             f"对品牌的说法偏负面{times.format(len(neg))}", neg[0]["_id"]))
        # fact_support（M2 简单 token 规则；精确比对留 M3）
        missing: list[str] = []
        first = None
        for s in hit:
            day = to_day(s.get("collected_at"))
            fn = _fact_numbers([f for f in known if in_force(f, day)])
            for c in _NUM_CLAIM.findall(s.get("raw_answer_full", "") or ""):
                m = _NUM_PLAIN.search(c)
                if m and m.group() not in fn:
                    first = first or s
                    if n == 1 or c not in missing:
                        missing.append(c)
        if first:
            sev = "med" if len(missing) >= 2 else "low"
            gaps.append(_gap(qid, "fact_support", sev,
                             f"回答里的这些数字在事实库里找不到：{'、'.join(missing[:5])}", first["_id"]))
    # coverage
    if not facts:
        gaps.append(_gap("-", "coverage", "high", f"知识库里没有「{entity}」的资料", None))

    # 上次给这个问题填过的自己的页面，带到新一轮，不用重填
    own_urls = {g["question_id"]: g["own_url"] for g in col("gap_reports").find(
        {"product_id": product_id, "own_url": {"$nin": [None, ""]}}).sort("created_at", 1)}

    now = datetime.now(timezone.utc)
    for g in gaps:
        g["report_id"] = f"gap-{uuid.uuid4().hex[:8]}"
        g["question_set_version"] = version
        g["platform"] = platform
        g["product_id"] = product_id
        g["diagnose_run_id"] = diagnose_run_id
        g["diagnose_number"] = diagnose_number
        g["created_at"] = now
        g["own_url"] = own_urls.get(g["question_id"], "")
        col("gap_reports").insert_one(g)

    by_type: dict[str, int] = {}
    for g in gaps:
        by_type[g["gap_type"]] = by_type.get(g["gap_type"], 0) + 1
    gaps_detail = [{k: (str(g[k]) if k == "snapshot_id" and g[k] is not None else g[k])
                    for k in ("report_id", "question_id", "gap_type", "severity",
                              "evidence", "snapshot_id", "missing_fact_ids")} for g in gaps]
    return {"version": version, "platform": platform, "entity": entity, "product_id": product_id,
            "collect_round": collect_round, "snapshots": len(snaps), "facts": len(facts), "gaps": len(gaps),
            "by_type": by_type, "gaps_detail": gaps_detail}
