"""发完盯结果：发出去的内容有没有被 AI 引用，对应的问题提到率怎么变。docs/09 §2.1。

每次都从快照现算，不调用模型，也不存结果。是不是同一篇用 sources.page_key 判断，变没变用 compare 的对照题和结论规则。
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from ..analysis.compare import _round_pairs, conclude, is_control, rate, source_note
from ..collector.platforms import PLATFORMS, platform_label
from ..db import col
from ..publish import sites
from ..utils.product_match import BASELINE_PRODUCT_ID, brand_config, find_mentions, own
from ..utils.snapshots import finished_rounds, is_brand_question, is_manual
from ..utils.soft_delete import audit, live
from .sources import has_source_info, page_key

MIN_ANSWERS = 10  # 前后两轮、补过的题和对照题各要有这么多条回答，少了不下结论（工程取舍）


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _records(product_id: str) -> list[dict[str, Any]]:
    """真的发出去了的内容，新的在前。官网部署留下的占位记录（dryrun://）不算。"""
    found = [r for r in col("publish_records").find(live({"product_id": own(product_id)}))
             if isinstance(r.get("published_at"), datetime) and (r.get("published_url") or "").lower().startswith(("http://", "https://"))]
    drafts = {d["draft_id"]: d for d in col("content_drafts").find(  # 草稿删了，发出去的还在，照样要看
        {"draft_id": {"$in": [r.get("draft_id") for r in found]}}, {"draft_id": 1, "title": 1, "question_id": 1})}
    out = []
    for r in found:
        draft = drafts.get(r.get("draft_id")) or {}
        ids = r.get("question_ids")
        if ids is None:  # 没有人选过，用草稿的那个问题
            ids = [q for q in [r.get("question_id") or draft.get("question_id")] if q]
        out.append({"record_id": r["record_id"], "title": draft.get("title") or "", "channel": r.get("channel") or "",
                    "owner": r.get("owner") or "", "url": r["published_url"], "published_at": _utc(r["published_at"]), "question_ids": ids})
    return sorted(out, key=lambda r: r["published_at"], reverse=True)


def _rounds(version: str, platform: str, product_id: str) -> list[dict[str, Any]]:
    """采完的轮次，从早到晚，带上这一轮最早和最晚是什么时候问的。每条回答引用了哪些网页、提没提到品牌，先在这里算好。"""
    out = []
    words, exclude = brand_config(product_id)
    for no in finished_rounds(version, platform, product_id):
        pairs = [(s, q) for s, q in _round_pairs(version, platform, no, product_id) if isinstance(s.get("collected_at"), datetime)]
        for s, _ in pairs:
            s["pages"] = {page_key(u) for u in s.get("cited_urls") or []}
            s["mentioned"] = bool(find_mentions(s["raw_answer_full"], words, exclude))
        if pairs:
            times = [_utc(s["collected_at"]) for s, _ in pairs]
            out.append({"round": no, "pairs": pairs, "first": min(times), "last": max(times)})
    return out


def _cited(rec: dict[str, Any], platform: str, rnd: dict[str, Any]) -> dict[str, Any] | None:
    """这一轮里引用了这篇的回答。只算发布以后问的；一条都没有时返回 None。"""
    rows = [(s, q) for s, q in rnd["pairs"] if _utc(s["collected_at"]) >= rec["published_at"]]
    if not rows:
        return None
    key = page_key(rec["url"])
    known = [(s, q) for s, q in rows if has_source_info({"snapshot": s})]
    hit = [(s, q) for s, q in known if key and key in s["pages"]]
    asked, hits = (Counter(s["question_id"] for s, _ in group) for group in (known, hit))
    texts = {s["question_id"]: (q or {}).get("text") or s["question_id"] for s, q in hit}
    searched = PLATFORMS[platform]["sources"] == "searched"  # 只是搜到，不能说成引用
    return {"platform": platform, "label": platform_label(platform), "round": rnd["round"], "manual": any(is_manual(s) for s, _ in rows),
            "asked": len(rows), "known": len(known), "hits": len(hit),
            "questions": [{"question_id": q, "text": texts[q], "hits": n, "asked": asked[q]} for q, n in sorted(hits.items(), key=lambda x: (-x[1], x[0]))],
            "state": "unknown" if not known else ("" if hit else "not_") + ("searched" if searched else "cited")}


def _change(platform: str, rounds: list[dict[str, Any]], ids: Iterable[str], spent: set[str], since: datetime) -> dict[str, Any]:
    """这些问题在发布前后的提到率。前一轮要全部在发布前问完，后一轮要全部在发布后才开始问。"""
    base = next((r for r in reversed(rounds) if r["last"] < since), None)
    cur = next((r for r in reversed(rounds) if r["first"] >= since), None)
    out = {"platform": platform, "label": platform_label(platform), "base": None, "cur": None, "control": None, "source_note": None}

    def cannot(status: str, text: str) -> dict[str, Any]:
        return {**out, "conclusion": {"status": status, "text": text}}

    if not ids:
        return cannot("no_question", "还没有选对应的问题")
    if not cur:
        return cannot("no_cur", "发布之后还没有采完新的一轮")
    if not base:
        return cannot("no_base", "没有发布之前采完的一轮，没法比")
    common = {s["question_id"] for s, _ in base["pairs"]} & {s["question_id"] for s, _ in cur["pairs"]}

    def pick(rnd: dict[str, Any], wanted: Any) -> dict[str, Any]:
        return {"round": rnd["round"], **rate([s["mentioned"] for s, q in rnd["pairs"] if s["question_id"] in common and wanted(s["question_id"], q)])}

    def target(qid: str, q: Any) -> bool:
        return qid in ids and not is_brand_question(q)

    def control(qid: str, q: Any) -> bool:
        return is_control(q) and qid not in spent
    out |= {"base": pick(base, target), "cur": pick(cur, target),
            "source_note": source_note(*((r["round"], [s for s, _ in r["pairs"]]) for r in (base, cur)))}
    ctl = {"base": pick(base, control), "cur": pick(cur, control)}
    out["control"] = ctl if ctl["base"]["n"] and ctl["cur"]["n"] else None
    said = conclude(out["base"], out["cur"], out["control"])
    if said["status"] in ("changed", "unchanged") and min(g["n"] for g in (out["base"], out["cur"], *ctl.values())) < MIN_ANSWERS:
        return cannot("too_few", f"看不出来：回答太少，补过内容的问题和对照题，前后两轮各要有 {MIN_ANSWERS} 条以上")
    return {**out, "conclusion": said}


def published(version: str, *, product_id: str) -> dict[str, Any]:
    """发出去的每一篇，和补过内容的问题合在一起的变化。各平台分开。"""
    records = _records(product_id)
    rounds = {p: rs for p in PLATFORMS if records and (rs := _rounds(version, p, product_id))}
    bank = list(col("questions").find(live({"product_id": product_id, "question_set_version": version})))
    controls = {q["question_id"]: q.get("text") or "" for q in bank if is_control(q)}
    usable = {q["question_id"] for q in bank if not is_brand_question(q)}
    spent = {q for r in records for q in r["question_ids"]} & set(controls)  # 发过内容的题，不能再当对照
    profiles = sites.load()
    names, site_of = {p["site_id"]: p["name"] for p in profiles}, sites.finder(profiles)

    overall = []
    for p, rs in rounds.items():
        # 从第一篇有问题可比的算起，不对应任何问题的不管
        first = min(r["published_at"] for r in [r for r in records if usable & set(r["question_ids"])] or records)
        cur = next((r for r in reversed(rs) if r["first"] >= first), None)
        ids = sorted({q for r in records if not cur or r["published_at"] <= cur["first"] for q in r["question_ids"]})
        overall.append({**_change(p, rs, ids, spent, first), "question_ids": ids})
    for r in records:
        found = site_of(r["url"])
        r["site"] = names.get(found, found)
        r["cited"] = [c for p, rs in rounds.items() for rnd in reversed(rs) if (c := _cited(r, p, rnd))]
        r["change"] = [_change(p, rs, r["question_ids"], spent, r["published_at"]) for p, rs in rounds.items()]
    return {"records": records, "overall": overall, "min_answers": MIN_ANSWERS,
            "spent_controls": [{"question_id": q, "text": controls[q]} for q in sorted(spent)]}


def set_questions(record: dict[str, Any], question_ids: list[str], user: dict[str, Any]) -> list[str]:
    """改这篇对应的问题，整份替换。题库里没有的问题不收；原来对应、后来从题库删掉的，自动去掉。"""
    ids, product_id = list(dict.fromkeys(question_ids)), record.get("product_id") or BASELINE_PRODUCT_ID
    have = {q["question_id"] for q in col("questions").find(live({"product_id": own(product_id), "question_id": {"$in": ids}}))}
    before = next((r["question_ids"] for r in _records(product_id) if r["record_id"] == record["record_id"]), [])
    if bad := [q for q in ids if q not in have and q not in before]:
        raise ValueError(f"有 {len(bad)} 个问题不在题库里，请刷新后再选")
    ids = [q for q in ids if q in have]
    if ids != before:
        col("publish_records").update_one({"_id": record["_id"]}, {"$set": {"question_ids": ids}})
        audit("publish_questions_set", actor=user, target=record["record_id"], detail={"before": before, "after": ids})
    return ids
