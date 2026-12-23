"""去哪发：每个问题在每家 AI 上引用或搜到了哪些网站和网页，这些网站能不能发。docs/05 §13。"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from ..collector.platforms import PLATFORMS, channel_of, platform_label
from ..db import col
from ..publish import sites
from ..runs.trace import diagnose_runs
from ..utils.product_match import brand_config, find_mentions
from ..utils.snapshots import finished_rounds, latest_round, round_filter, valid_snapshots
from ..utils.soft_delete import live
from .rivals import owner_finder
from .sources import cited_by_question, has_source_info


def _rows(scope: dict[str, Any], collect_round: int) -> list[dict[str, Any]]:
    """一个平台一轮的回答，范围和报表一样。"""
    return [{"snapshot": s, "question": q} for s, q in valid_snapshots({
        **scope, "collect_round": round_filter(collect_round), "collect_path": channel_of(scope["platform"]),
        "scoring_eligible": True, "is_sample": {"$ne": True}})]


def _gaps(scope: dict[str, Any]) -> tuple[int | None, set[str]]:
    """(最近一次诊断看的是第几轮, 查出缺口的问题)。和内容生成页列出来的一致，那里才写得了。"""
    last = next(iter(diagnose_runs(scope)), {})
    found = col("gap_reports").find(live({**scope, "diagnose_number": last.get("diagnose_number")}), {"question_id": 1})
    return last.get("collect_round"), {g["question_id"] for g in found}


def _in_turn(listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个平台各按自己的次数排，再轮流往下取。有的平台记引用、有的记搜到，次数不能加在一起排。"""
    best: dict[str, tuple[int, int]] = {}  # 网站 -> 它排得最靠前的 (名次, 第几个平台)
    for i, p in enumerate(PLATFORMS):
        mine = sorted((s for s in listed if s["times"].get(p)), key=lambda s: (-s["times"][p], s["name"]))
        for rank, s in enumerate(mine):
            best[s["site"]] = min(best.get(s["site"], (rank, i)), (rank, i))
    return sorted(listed, key=lambda s: (best.get(s["site"], (len(listed), 0)), s["name"]))


def where_to_publish(version: str, *, product_id: str) -> dict[str, Any]:
    """每个平台各看自己最近采完的一轮。没有数据的平台、问题照样列出来，由页面写明原因。"""
    words, exclude = brand_config(product_id)
    profiles = sites.load()
    site_of = sites.finder(profiles)
    owner_of = owner_finder(product_id)
    scope = {"question_set_version": version, "product_id": product_id}
    questions = {q["question_id"]: q.get("text") or "" for q in col("questions").find(live({**scope, "frozen": True}))}
    cells: dict[str, dict[str, Any]] = {qid: {} for qid in questions}
    totals: dict[str, Counter] = defaultdict(Counter)
    platforms = []
    for p in PLATFORMS:
        mine = {**scope, "platform": p}
        done = finished_rounds(version, p, product_id)
        latest = latest_round(version, p, product_id)
        if PLATFORMS[p].get("manual") and not latest:  # 只能手动导入的，没导过就不列
            continue
        rows = _rows(mine, done[-1]) if done else []
        cited = cited_by_question(rows, site_of)
        mentioned = Counter(r["snapshot"]["question_id"] for r in rows
                            if find_mentions(r["snapshot"]["raw_answer_full"], words, exclude))
        owners = [{(owner_of(u) or {}).get("kind") for u in r["snapshot"].get("cited_urls") or []} for r in rows if has_source_info(r)]
        whose = Counter(kind for kinds in owners for kind in kinds)  # 一条回答引用几个都只算一次
        diagnosed, gaps = _gaps(mine)
        for r in rows:  # 题库里已经找不到的问题，也不能漏掉它的回答
            qid = r["snapshot"]["question_id"]
            questions.setdefault(qid, (r["question"] or {}).get("text") or "")
            cells.setdefault(qid, {})
        for qid in cells:
            cells[qid][p] = {**cited.get((qid, p), {"asked": 0, "known": 0, "sites": []}),
                             "mentioned": mentioned[qid], "gap": qid in gaps}
            for s in cells[qid][p]["sites"]:
                for page in s["pages"]:
                    page["owner"] = owner_of(page["url"])
                totals[s["site"]][p] += s["times"]
        platforms.append({
            "platform": p, "label": platform_label(p), "sources": PLATFORMS[p]["sources"],
            "round": done[-1] if done else None, "diagnosed_round": diagnosed,
            "state": "ok" if done else "partial" if latest else "none",
            "asked": len(rows), "known": sum(c["known"] for c in cited.values()),
            "whose": {k: whose[k] for k in ("own", "article", "rival")}})

    def order(qid: str) -> tuple[bool, float]:
        asked, hit = (sum(c[k] for c in cells[qid].values()) for k in ("asked", "mentioned"))
        return not asked, hit / asked if asked else 0

    named = {p["site_id"]: p for p in profiles}
    listed = [{"site": s, "name": named[s]["name"] if s in named else s, "times": totals.get(s, {}), "profile": named.get(s),
               "owner": owner_of(f"https://{(named[s]['domains'] or [s])[0] if s in named else s}/")}
              for s in {**totals, **named}]
    return {"platforms": platforms,
            "sites": _in_turn(listed),
            "questions": [{"question_id": qid, "text": questions[qid], "platforms": cells[qid]} for qid in sorted(cells, key=order)]}
