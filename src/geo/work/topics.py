"""选题矩阵：一个问题一行，AI 提没提到、资料缺不缺、写了没、发了没，都在这一行。docs/31 §3.2。"""
from __future__ import annotations

from typing import Any

from ..collector.platforms import PLATFORMS, platform_label
from ..content.formats import FORMATS
from ..content.review import publish_block
from ..db import col
from ..publish.records import standing
from ..report.metrics import latest_by_question
from ..utils.snapshots import finished_rounds, is_brand_question
from ..utils.soft_delete import live
from .tasks import OPEN

# 同一种稿写过几次时，格子里显示走得最远的那篇
_FAR = ("out", "ready", "review", "writing", "lack", "failed")


def _state(d: dict[str, Any], out: set[str]) -> str:
    """writing 在写、lack 缺资料、failed 没写成、review 等审核、ready 可以发、out 发出去了。"""
    if d["draft_id"] in out:
        return "out"
    if d["status"] != "approved":
        return {"pending_fact": "lack", "failed": "failed"}.get(d["status"], "writing")
    return "review" if publish_block(d) else "ready"


def matrix(version: str, product_id: str) -> dict[str, Any]:
    """只列定稿的正式问题，每题看最近一次问它的结果。最该做的在前：AI 提到得少的先，一样少的看有没有动手。"""
    mine = {"product_id": product_id}
    hits: dict[str, dict[str, list[int]]] = {}
    platforms = []
    for p in PLATFORMS:
        if done := finished_rounds(version, p, product_id):
            platforms.append({"platform": p, "label": platform_label(p), "round": done[-1]})
            for qid, k_n in latest_by_question(version, p, product_id).items():
                hits.setdefault(qid, {})[p] = k_n
    published: dict[str, int] = {}
    out = set()
    for r in col("publish_records").find(standing(mine), {"draft_id": 1, "question_id": 1, "question_ids": 1}):
        out.add(r.get("draft_id"))
        ids = r.get("question_ids")
        for qid in [r.get("question_id")] if ids is None else ids:
            published[qid] = published.get(qid, 0) + 1
    drafts: dict[str, dict[str, dict[str, str]]] = {}
    for d in col("content_drafts").find(live(mine), {"before": 0, "steps": 0}).sort("created_at", 1):
        cell = {"draft_id": d["draft_id"], "state": _state(d, out)}
        kind = "patch" if d.get("kind") == "patch" else d.get("format") or "qa"
        row = drafts.setdefault(d.get("question_id"), {})
        if kind not in row or _FAR.index(cell["state"]) <= _FAR.index(row[kind]["state"]):
            row[kind] = cell
    lacks: dict[str, set[str]] = {}
    for f in col("pending_facts").find(live({**mine, "status": "pending"}), {"question_id": 1, "need": 1, "missing_desc": 1}):
        lacks.setdefault(f.get("question_id"), set()).add(f.get("need") or f.get("missing_desc") or "")
    tasks = {t["question_id"]: {k: t.get(k) for k in ("task_id", "kind", "assignee", "due", "status")}
             for t in col("tasks").find(live({**mine, "status": {"$in": OPEN}, "question_id": {"$ne": None}})).sort("due", -1)}
    rows = []
    for q in col("questions").find(live({**mine, "question_set_version": version, "frozen": True})):
        qid = q["question_id"]
        said = hits.get(qid, {})
        rows.append({"question_id": qid, "text": q.get("text") or "", "layer": q.get("intent_layer"), "branded": is_brand_question(q),
                     "control": bool(q.get("is_control")), "hits": said, "asked": sum(n for _, n in said.values()), "mentioned": sum(k for k, _ in said.values()),
                     "drafts": drafts.get(qid, {}), "published": published.get(qid, 0), "lacks": len(lacks.get(qid, ())), "task": tasks.get(qid)})

    def order(r: dict[str, Any]) -> tuple:
        rate = r["mentioned"] / r["asked"] if r["asked"] else 0.5  # 没测过的放中间
        return r["branded"] or r["control"], rate, bool(r["drafts"] or r["published"]), r["text"]
    return {"platforms": platforms, "formats": {k: f.label for k, f in FORMATS.items()}, "rows": sorted(rows, key=order)}
