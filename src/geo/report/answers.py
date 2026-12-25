"""回答浏览：一条一条看 AI 的原话，标出提到了谁、哪句说错了、引用了哪里、分是怎么来的。docs/31 §2.3。"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from ..collector.platforms import PLATFORMS, platform_label
from ..db import col
from ..scoring.engine import RULE_VERSION
from ..utils.product_match import brand_config, find_mentions
from ..utils.snapshots import finished_rounds, is_brand_question, is_manual, latest_round
from ..utils.soft_delete import live
from . import rivals
from .metrics import rows_of
from .mistakes import outcome
from .sources import has_source_info, main_site

SHOW = ("all", "hit", "miss", "bad", "wrong")  # 全部、提到我们、没提到、说我们不好、说错了
PAGE = 20
DIMS = {"mention": "提到没有", "rank_pr": "第几个被说到", "recommend": "推荐不推荐", "acc": "说得对不对"}


def _why(key: str, dim: dict[str, Any], claims: list[dict[str, Any]]) -> str:
    """这一项的依据，写成人看得懂的话。"""
    if key == "rank_pr" and dim.get("order"):
        return "先后说到：" + "、".join(dim["order"])
    if key == "recommend" and (quoted := re.search("依据「(.*)」", dim.get("evidence") or "", re.S)):
        return f"原话「{quoted[1]}」"
    if key == "acc":
        n = Counter(c["verdict"] for c in claims)
        return f"{n['supported']} 处说对，{n['contradicted']} 处说错，{n['unverified']} 处查不到依据"
    return dim.get("evidence") or ""


def _snippet(text: str, at: int | None) -> str:
    """提到我们的，从那一句前面一点开始截。"""
    start = max(0, (at or 0) - 30)
    cut = " ".join(text[start:start + 130].split())
    return ("…" if start else "") + cut + ("…" if start + 130 < len(text) else "")


def citation_state(snapshot: dict[str, Any]) -> str:
    """引用四态：cited 有引用、none 没有引用、missing 没拿到来源信息、unsupported 平台只给搜到的网页。"""
    if PLATFORMS.get(snapshot.get("platform"), {}).get("sources") == "searched":
        return "unsupported"
    return "missing" if not has_source_info({"snapshot": snapshot}) else "cited" if snapshot.get("cited_urls") else "none"


def _item(row: dict[str, Any], words: list[str], exclude: list[str], others: list[dict[str, Any]]) -> dict[str, Any]:
    s, score = row["snapshot"], row["score"] or {}
    dims = score.get("dimensions") or {}
    spots = find_mentions(s["raw_answer_full"], words, exclude)
    return {
        "snapshot_id": str(s["_id"]), "question_id": s["question_id"], "question": (row["question"] or {}).get("text") or "",
        "search_state": s.get("search_state", "unknown"),
        "citation_state": citation_state(s),
        "branded": is_brand_question(row["question"]), "repeat_idx": s.get("repeat_idx") or 1, "collected_at": s.get("collected_at"),
        "hit": bool(spots), "rank": (dims.get("rank_pr") or {}).get("rank") or None, "category": (dims.get("recommend") or {}).get("category"),
        "wrong": Counter(outcome(i) for i in score.get("acc_items") or [])["contradicted"], "scored": bool(row["score"]),
        "rivals": list(dict.fromkeys(m["name"] for m in rivals.names_in(s["raw_answer_full"], others))),
        "sources": len(s.get("cited_urls") or []) if has_source_info(row) else None,
        "snippet": _snippet(s["raw_answer_full"], spots[0]["start"] if spots else None)}


def _keep(item: dict[str, Any], show: str) -> bool:
    return {"all": True, "hit": item["hit"], "miss": not item["hit"], "bad": item["category"] == "negative", "wrong": bool(item["wrong"])}[show]


def browse(version: str, product_id: str, *, platform: str | None = None, collect_round: int | None = None, question_id: str | None = None,
           show: str = "all", text: str = "", page: int = 1, matrix: bool = False) -> dict[str, Any]:
    """一家 AI 一轮的回答。没指定时，看有回答的第一家、最近的一轮；指定了问题，就看最近问过它的那一轮。"""
    have = []
    for p in PLATFORMS:
        rounds = finished_rounds(version, p, product_id) or [r for r in [latest_round(version, p, product_id)] if r]
        if rounds:
            have.append({"platform": p, "label": platform_label(p), "rounds": rounds[::-1]})
    chosen = next((h for h in have if h["platform"] == platform), have[0] if have else None)
    if not chosen:
        return {"platforms": [], "platform": None, "round": None, "counts": dict.fromkeys(SHOW, 0), "questions": [], "items": [], "pages": 0, "page": 1}
    asked = {s.get("collect_round") or 1 for s in col("eval_snapshots").find(live({"question_set_version": version, "platform": chosen["platform"], "product_id": product_id,
                                                                                   "question_id": question_id}), {"collect_round": 1})} if question_id else set()
    number = collect_round if collect_round in chosen["rounds"] else next((r for r in chosen["rounds"] if r in asked), chosen["rounds"][0])
    rows = rows_of(version, chosen["platform"], number, product_id)
    questions = {r["snapshot"]["question_id"]: (r["question"] or {}).get("text") or "" for r in rows}
    words, exclude = brand_config(product_id)
    others = rivals.config(product_id)["rivals"]
    rows = [r for r in rows if (not question_id or r["snapshot"]["question_id"] == question_id)
            and (not text or text.lower() in r["snapshot"]["raw_answer_full"].lower())]
    items = sorted((_item(r, words, exclude, others) for r in rows), key=lambda i: (i["branded"], i["question"], i["repeat_idx"]))
    listed = [i for i in items if _keep(i, show)]
    # 矩阵以整题分页，重复采样不能被分页边界拆开。统计仍按回答计算。
    groups = list(dict.fromkeys(i["question_id"] for i in listed)) if matrix else []
    pages = -(-len(groups) // 12) if matrix else -(-len(listed) // PAGE)
    page = min(max(page, 1), max(pages, 1))
    if matrix:
        selected = set(groups[(page - 1) * 12:page * 12])
        visible = [i for i in listed if i["question_id"] in selected]
    else:
        visible = listed[(page - 1) * PAGE:page * PAGE]
    return {"platforms": have, "platform": chosen["platform"], "round": number,
            "counts": {k: sum(_keep(i, k) for i in items) for k in SHOW},
            "questions": [{"question_id": k, "text": v} for k, v in sorted(questions.items(), key=lambda x: x[1])],
            "items": visible, "pages": pages, "page": page}


def detail(snapshot: dict[str, Any]) -> dict[str, Any]:
    """一条回答的全文。marks 是要标出来的位置，互相不重叠：说错的最先，其次是我们，再是竞品。"""
    product_id, text = snapshot["product_id"], snapshot["raw_answer_full"]
    words, exclude = brand_config(product_id)
    score = col("scores").find_one({"snapshot_id": snapshot["_id"], "rule_version": RULE_VERSION})
    question = col("questions").find_one({k: snapshot.get(k) for k in ("question_id", "question_set_version", "product_id")})
    row = {"snapshot": snapshot, "question": question, "score": score}
    marks: list[dict[str, Any]] = []

    def add(kind: str, start: int, end: int, name: str = "") -> None:
        if start >= 0 and not any(m["start"] < end and start < m["end"] for m in marks):
            marks.append({"kind": kind, "start": start, "end": end, "name": name})
    claims = [{**{k: i.get(k) for k in ("category", "claim", "span", "basis")}, "verdict": outcome(i)} for i in (score or {}).get("acc_items") or []]
    for c in claims:
        if c["verdict"] == "contradicted" and c["span"]:
            add("wrong", at := text.find(c["span"]), at + len(c["span"]))
    for m in find_mentions(text, words, exclude):
        add("own", m["start"], m["start"] + len(m["text"]))
    others = rivals.config(product_id)["rivals"]
    for m in rivals.names_in(text, others):
        add("rival", m["start"], m["end"], m["name"])
    owner = rivals.owner_finder(product_id)
    dims = (score or {}).get("dimensions") or {}
    return {**_item(row, words, exclude, others), "text": text, "marks": sorted(marks, key=lambda m: m["start"]),
            "platform": snapshot["platform"], "platform_label": platform_label(snapshot["platform"]), "round": snapshot.get("collect_round") or 1,
            "model": snapshot.get("model_or_product_version"), "manual": is_manual(snapshot), "claims": claims,
            "urls": [{"url": u, "site": main_site(u), "owner": owner(u)} for u in dict.fromkeys(snapshot.get("cited_urls") or [])],
            "score": None if not score else {
                "total": score["total_score"], "rule_version": score["rule_version"], "computed_at": score.get("computed_at"),
                "parts": [{"key": k, "label": label, "weight": dims[k]["weight"], "score": dims[k]["score"], "why": _why(k, dims[k], claims)}
                          if k in dims else {"key": k, "label": label, "weight": None, "score": None, "why": ""} for k, label in DIMS.items()]}}
