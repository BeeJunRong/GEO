"""缺口诊断引擎（M2）：纯规则，非模型。docs/07。

三类缺口：visibility（提及/位次/情感）、fact_support（答案断言 vs 事实库）、coverage（知识库覆盖）。
每条缺口带 evidence（snapshot/fact 引用）；重跑幂等（同 version+platform 覆盖）。
仅消费 collect_path=c_web 且 scoring_eligible 且非示例的快照（A-04）。
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.snapshots import valid_snapshots
from ..utils.soft_delete import live

RANK_THRESHOLD = 3
DEFAULT_ENTITY = "华为手机"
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
    }


def diagnose(version: str = "formal", platform: str = "doubao",
             entity: str = DEFAULT_ENTITY, product_id: str = "p-huawei-phone",
             diagnose_run_id: str | None = None,
             diagnose_number: int | None = None) -> dict[str, Any]:
    snaps = [s for s, _ in valid_snapshots({
        "question_set_version": version, "platform": platform,
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": {"$ne": True},
        "product_id": product_id,
    })]
    facts = list(col("brand_facts").find(live({"entity": entity, "product_id": product_id})))
    fn = _fact_numbers(facts)

    gaps: list[dict[str, Any]] = []
    for s in snaps:
        qid = s["question_id"]
        sid = s["_id"]
        base = f"snapshot {sid}"
        # visibility
        if not s.get("mentions_brand"):
            gaps.append(_gap(qid, "visibility", "high", f"{base}: 未提及品牌", sid))
        else:
            rank = s.get("brand_rank")
            if rank is not None and rank > RANK_THRESHOLD:
                gaps.append(_gap(qid, "visibility", "med", f"{base}: 位次 {rank} > {RANK_THRESHOLD}", sid))
            if s.get("sentiment") == "negative":
                gaps.append(_gap(qid, "visibility", "high", f"{base}: 负面情感", sid))
        # fact_support（M2 简单 token 规则；精确比对留 M3）
        claims = _NUM_CLAIM.findall(s.get("raw_answer_full", "") or "")
        missing = [c for c in claims if _NUM_PLAIN.search(c) and _NUM_PLAIN.search(c).group() not in fn]
        if s.get("mentions_brand") and missing:
            sev = "med" if len(missing) >= 2 else "low"
            gaps.append(_gap(qid, "fact_support", sev,
                             f"{base}: 答案断言数字 {missing[:5]} 未在事实库命中", sid))
    # coverage
    if not facts:
        gaps.append(_gap("-", "coverage", "high", f"知识库无实体「{entity}」的事实", None))

    # 轮次保留：缺口挂 diagnose_run_id/diagnose_number（第几轮）；跨轮不 wipe，
    # 幂等仅在重放同一 diagnose_run 时覆盖该轮。
    del_q: dict[str, Any] = {"question_set_version": version, "platform": platform,
                             "product_id": product_id}
    if diagnose_run_id:
        del_q["diagnose_run_id"] = diagnose_run_id
    col("gap_reports").delete_many(del_q)
    now = datetime.now(timezone.utc)
    for g in gaps:
        g["report_id"] = f"gap-{uuid.uuid4().hex[:8]}"
        g["question_set_version"] = version
        g["platform"] = platform
        g["product_id"] = product_id
        g["diagnose_run_id"] = diagnose_run_id
        g["diagnose_number"] = diagnose_number
        g["created_at"] = now
        col("gap_reports").insert_one(g)

    by_type: dict[str, int] = {}
    for g in gaps:
        by_type[g["gap_type"]] = by_type.get(g["gap_type"], 0) + 1
    gaps_detail = [{k: (str(g[k]) if k == "snapshot_id" and g[k] is not None else g[k])
                    for k in ("report_id", "question_id", "gap_type", "severity",
                              "evidence", "snapshot_id", "missing_fact_ids")} for g in gaps]
    return {"version": version, "platform": platform, "entity": entity, "product_id": product_id,
            "snapshots": len(snaps), "facts": len(facts), "gaps": len(gaps),
            "by_type": by_type, "gaps_detail": gaps_detail}