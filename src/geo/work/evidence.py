"""任务为什么要做：是哪几轮、哪几条回答引出来的。写稿和审稿的人从这里看回原文。"""
from __future__ import annotations

from typing import Any

from bson import ObjectId

from ..collector.platforms import platform_label
from ..db import col
from ..report.answers import citation_state
from ..utils.soft_delete import live, now

SHOWN = 6  # 每条依据最多列几条回答，其余的到「回答」页看


def collect(product_id: str, question_id: str | None, *, gap_id: str | None = None, special_id: str | None = None) -> list[dict[str, Any]]:
    """从缺口或者专项诊断里取依据。不是这个品牌、这个问题的，或者专项还没查完的，不收。"""
    out = []
    if gap_id:
        gap = col("gap_reports").find_one(live({"report_id": gap_id, "product_id": product_id}))
        if not gap or gap["question_id"] != question_id:
            raise ValueError("这个缺口不是这个问题的，请刷新后再建")
        snap = col("eval_snapshots").find_one({"_id": gap["snapshot_id"]}) if gap.get("snapshot_id") else None
        out.append({"key": gap_id, "gap_id": gap_id, "why": gap.get("evidence") or "", "rounds": [snap.get("collect_round") or 1] if snap else [],
                    "snapshot_ids": [str(snap["_id"])] if snap else [], "platform": gap.get("platform")})
    if special_id:
        case = col("special_diagnoses").find_one(live({"special_id": special_id, "product_id": product_id}))
        if not case or case["status"] != "done":
            raise ValueError("专项诊断要负责人确认、查完以后才能转成任务")
        q = next((q for q in case["questions"] if q["question_id"] == question_id), None)
        if not q:
            raise ValueError("这次专项诊断里没有这个问题")
        out.append({"key": special_id, "special_id": special_id, "platform": case["platform"], "rounds": [case["base_round"], case["cur_round"]],
                    "why": f"提到的次数从 {q['base'][0]}/{q['base'][1]} 降到 {q['cur'][0]}/{q['cur'][1]}", "snapshot_ids": [*q["cur_ids"], *q["base_ids"]]})
    return [{"gap_id": None, "special_id": None, **e, "at": now()} for e in out]


def _answers(product_id: str, ids: list[str]) -> list[dict[str, Any]]:
    """每一轮都要看得到，所以各轮轮流取。"""
    by_round: dict[int, list[dict[str, Any]]] = {}
    for s in col("eval_snapshots").find(live({"_id": {"$in": [ObjectId(i) for i in ids]}, "product_id": product_id})).sort([("collect_round", -1), ("repeat_idx", 1)]):
        by_round.setdefault(s.get("collect_round") or 1, []).append(s)
    each = SHOWN // max(1, len(by_round))
    picked = [s for group in by_round.values() for s in group[:each]]
    texts = {q["question_id"]: q.get("text") for q in col("questions").find({"product_id": product_id, "question_id": {"$in": [s["question_id"] for s in picked]}})}
    return [{"snapshot_id": str(s["_id"]), "question": s.get("question_text") or texts.get(s["question_id"]) or "", "round": s.get("collect_round") or 1,
             "repeat": s.get("repeat_idx") or 1, "collected_at": s.get("collected_at"), "text": s["raw_answer_full"],
             "urls": list(dict.fromkeys(s.get("cited_urls") or [])), "citation_state": citation_state(s)} for s in picked]


def trace(product_id: str, question_id: str | None, gap_id: str | None = None) -> list[dict[str, Any]]:
    """一篇稿是由哪些回答引出来的：这个问题的写稿、补资料任务里记的依据，加上稿子对应的缺口。"""
    found = {e["key"]: e for t in col("tasks").find(live({"product_id": product_id, "question_id": question_id, "kind": {"$in": ["write", "fact", "page"]}}))
             for e in t.get("evidence") or []} if question_id else {}
    if gap_id and gap_id not in found:
        try:
            found |= {e["key"]: e for e in collect(product_id, question_id, gap_id=gap_id)}
        except ValueError:  # 缺口后来删了
            pass
    return [{**{k: e[k] for k in ("key", "why", "rounds", "platform", "at")}, "platform_label": platform_label(e["platform"]) if e["platform"] else "",
             "total": len(e["snapshot_ids"]), "answers": _answers(product_id, e["snapshot_ids"])} for e in sorted(found.values(), key=lambda e: str(e["at"]), reverse=True)]
