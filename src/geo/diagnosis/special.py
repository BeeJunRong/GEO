"""专项诊断：一轮的提到率真的掉了，先记下来等负责人确认，确认了才查。

触发只看同一平台前后两轮的共同题，样本要够，对照题要没有跟着降。确认前只有触发时的依据，不诊断、不复测、不改任何内容。
确认后跑一次规则诊断（不调用模型和外部接口），记下谁在什么时候批的、看的哪两轮、结论是什么。复测要另外走预估和额度。
"""
from __future__ import annotations

import uuid
from datetime import timedelta, timezone
from typing import Any

from pymongo.errors import DuplicateKeyError

from ..analysis.compare import MIN_ANSWERS, compare_rounds, is_control
from ..collector.platforms import PLATFORMS, platform_label
from ..db import col
from ..report.metrics import common_rows
from ..report.sources import source_change
from ..utils.product_match import brand_config, find_mentions
from ..utils.snapshots import finished_rounds, is_core
from ..utils.soft_delete import audit, live, now
from .engine import run_diagnosis

STATUS = {"pending": "等负责人确认", "running": "正在查", "done": "查完了", "rejected": "不查", "failed": "没查成，可以再试"}
STUCK = timedelta(minutes=10)  # 查到一半程序被关掉的，过这么久可以重新确认


class NotNow(ValueError):
    """这条已经有人处理过了。"""


def _numbers(g: dict[str, Any]) -> dict[str, Any]:
    return {k: g[k] for k in ("k", "n", "ci")}


def _fallen(rows: dict[int, list[dict[str, Any]]], product_id: str) -> list[dict[str, Any]]:
    """哪几道题比上一轮少提到了，各是哪几条回答。降得多的在前。"""
    words, exclude = brand_config(product_id)
    each: dict[str, dict[str, Any]] = {}
    for side, group in zip(("base", "cur"), rows.values()):
        for r in group:
            if not is_core(r["question"]) or is_control(r["question"]):
                continue
            q = each.setdefault(r["snapshot"]["question_id"], {"question_id": r["snapshot"]["question_id"], "text": r["question"]["text"],
                                                               "base": [0, 0], "cur": [0, 0], "base_ids": [], "cur_ids": []})
            q[side][0] += bool(find_mentions(r["snapshot"]["raw_answer_full"], words, exclude))
            q[side][1] += 1
            q[f"{side}_ids"].append(str(r["snapshot"]["_id"]))

    def drop(q: dict[str, Any]) -> float:
        return q["base"][0] / q["base"][1] - q["cur"][0] / q["cur"][1]
    return sorted((q for q in each.values() if drop(q) > 0), key=drop, reverse=True)


def watch(job: dict[str, Any]) -> dict[str, Any] | None:
    """新的一轮和前一轮比。没有真的变低返回 None；变低了返回 {compare, why, case}，case 为空说明不能排除平台自己变了，只提醒。"""
    version, platform, cur, product_id = (job[k] for k in ("question_set_version", "platform", "collect_round", "product_id"))
    before = [r for r in finished_rounds(version, platform, product_id) if r < cur]
    if not before:
        return None
    c = compare_rounds(version, platform, cur, before[-1], product_id=product_id, save=False)
    was, is_now = c["base"], c["cur"]
    if min(was["n"], is_now["n"]) < MIN_ANSWERS or is_now["ci"][1] >= was["ci"][0]:
        return None
    if c["conclusion"]["status"] != "changed":
        why = {"no_control": "没有对照题，不能排除是平台自己变了", "too_few": "对照题的回答太少，不能排除是平台自己变了"}.get(
            c["conclusion"]["status"], "对照题也在降，多半是平台自己变了")
        return {"compare": c, "why": why, "case": None}
    doc = {"_id": f"{product_id}:{version}:{platform}:{cur}", "special_id": f"sd-{uuid.uuid4().hex[:8]}", "product_id": product_id, "question_set_version": version,
           "platform": platform, "base_round": before[-1], "cur_round": cur, "status": "pending", "common_questions": c["common_questions"],
           "base": _numbers(was), "cur": _numbers(is_now), "control": {"questions": c["control"]["questions"], **{k: _numbers(c["control"][k]) for k in ("base", "cur")}},
           "source_note": c["source_note"], "questions": _fallen(common_rows(version, platform, product_id, [before[-1], cur]), product_id),
           "review": None, "result": None, "created_at": now()}
    try:  # 编号由品牌、平台和轮次定，同一轮只会有一条
        col("special_diagnoses").insert_one(doc)
    except DuplicateKeyError:
        doc = col("special_diagnoses").find_one({"_id": doc["_id"]})
    return {"compare": c, "why": "对照题没有跟着降", "case": doc}


def _stuck(doc: dict[str, Any]) -> bool:
    """查到一半断了的，页面上要能重新确认。"""
    at = (doc.get("review") or {}).get("at")
    return doc["status"] == "running" and bool(at) and at.replace(tzinfo=at.tzinfo or timezone.utc) < now() - STUCK


def view(doc: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in doc.items() if k != "_id"}, "platform_label": platform_label(doc["platform"]), "status_label": STATUS[doc["status"]], "stuck": _stuck(doc)}


def listing(product_id: str) -> list[dict[str, Any]]:
    return [view(d) for d in col("special_diagnoses").find(live({"product_id": product_id})).sort("created_at", -1)]


def _conclude(doc: dict[str, Any]) -> dict[str, Any]:
    run = run_diagnosis(doc["question_set_version"], doc["platform"], product_id=doc["product_id"], collect_round=doc["cur_round"], special=True)
    rows = common_rows(doc["question_set_version"], doc["platform"], doc["product_id"], [doc["base_round"], doc["cur_round"]])
    sources = {"kind": PLATFORMS[doc["platform"]]["sources"], **source_change(rows[doc["base_round"]], rows[doc["cur_round"]])}
    fallen = {q["question_id"] for q in doc["questions"]}
    gaps = [{k: g[k] for k in ("report_id", "question_id", "gap_type", "severity", "evidence")} for g in run["gaps_detail"] if g["question_id"] in fallen]
    b, c, ctl = doc["base"], doc["cur"], doc["control"]
    text = (f"第 {doc['base_round']} 轮到第 {doc['cur_round']} 轮，不算对照题，提到率从 {b['k']}/{b['n']} 降到 {c['k']}/{c['n']}；"
            f"对照题从 {ctl['base']['k']}/{ctl['base']['n']} 到 {ctl['cur']['k']}/{ctl['cur']['n']}，没有跟着降。"
            f"有 {len(doc['questions'])} 道题比上一轮少提到。"
            f"{'搜到' if sources['kind'] == 'searched' else '引用'}的网站少了 {len(sources['gone'])} 个，多了 {len(sources['added'])} 个，{len(sources['unsure'])} 个拿不准。"
            "这些变化是同时发生的，不能证明谁是原因，要看原文再判断。")
    return {"text": text, "gaps": gaps, "sources": sources, "finished_at": now(), **{k: run[k] for k in ("diagnose_run_id", "diagnose_number")}}


def decide(doc: dict[str, Any], ok: bool, note: str, user: dict[str, Any]) -> dict[str, Any]:
    """负责人确认或者不查。同时点几次只会查一次。"""
    if not ok and not note.strip():
        raise ValueError("写一下为什么不查")
    waiting: list[dict[str, Any]] = [{"status": "pending"}, {"status": "failed"}]
    if ok:
        waiting.append({"status": "running", "review.at": {"$lt": now() - STUCK}})
    review = {"by": user["username"], "at": now(), "ok": ok, "note": note.strip()}
    if not col("special_diagnoses").update_one({"_id": doc["_id"], "$or": waiting}, {"$set": {"status": "running" if ok else "rejected", "review": review}}).modified_count:
        raise NotNow("这条已经有人处理过了，请刷新后再看")
    audit("special_confirmed" if ok else "special_rejected", actor=user, target=doc["special_id"],
          detail={**{k: doc[k] for k in ("product_id", "platform", "base_round", "cur_round")}, "note": note.strip()})
    if ok:
        try:
            new = {"status": "done", "result": _conclude(doc)}
        except Exception as exc:  # noqa: BLE001  # 详情在 diagnose_runs.error
            new = {"status": "failed", "result": {"error": type(exc).__name__}}
        col("special_diagnoses").update_one({"_id": doc["_id"], "review.at": review["at"]}, {"$set": new})
    return view(col("special_diagnoses").find_one({"_id": doc["_id"]}))
