"""一次写几篇、定时写稿：从选题矩阵里挑题，逐个排队。只出草稿，发出去之前仍然要两个人审。docs/31 §3.2、§5.1。

每写一篇都要调用几次模型，所以有三道限制：一次最多 MOST 篇，定时的一次最多 PER_PLAN 篇，等审核的够 WAITING 篇定时的就先停。
"""
from __future__ import annotations

from typing import Any

from ..content.formats import FORMATS
from ..content.generator import queue_draft
from ..db import col
from ..facts.store import usable_facts
from ..jobs.store import JobError
from ..utils.soft_delete import audit, live
from .topics import matrix

MOST = 10
PER_PLAN = 5
WAITING = 20
VERSION = "formal"


def write_many(product_id: str, question_ids: list[str], fmt: str, user: dict[str, Any]) -> dict[str, Any]:
    """人选好的几题各写一篇。写不了的跳过，并说明为什么。"""
    rows = {r["question_id"]: r for r in matrix(VERSION, product_id)["rows"]}
    queued, skipped = [], []
    for qid in dict.fromkeys(question_ids):
        row = rows.get(qid)
        have = (row or {}).get("drafts", {}).get(fmt)
        why = ("没有这个定稿的问题" if not row else "是对照题，写了就不能再当对照" if row["control"]
               else f"「{FORMATS[fmt].label}」已经有一篇了" if have and have["state"] not in ("failed", "lack") else "")
        if not why:
            try:
                res = queue_draft(None, fmt, product_id=product_id, actor=user, question_id=qid)
                why = res["message"]
                audit("content_generated", actor=user, target=qid, detail={"status": res["status"], "draft_id": res["draft_id"], "format": fmt, "site": ""})
            except JobError as exc:  # 刚好有人同时点了
                why = str(exc)
        if why:
            skipped.append({"question_id": qid, "text": (row or {}).get("text") or qid, "why": why})
        else:
            queued.append(res["draft_id"])
    return {"queued": queued, "skipped": skipped}


def write_next(product_id: str, fmt: str, count: int, user: dict[str, Any]) -> dict[str, Any]:
    """定时写：最该写、还没动手的几题。没写成的不自己重试，等人看过再说。"""
    if not usable_facts(product_id):
        raise JobError("知识库里没有能用的资料，请先补事实")
    waiting = col("content_drafts").count_documents(live({"product_id": product_id, "$or": [
        {"status": {"$in": ["queued", "writing"]}}, {"status": "approved", "publishable": {"$ne": True}}]}))
    if waiting >= WAITING:
        return {"queued": [], "text": f"有 {waiting} 篇在写或者等审核，先审完再写新的"}
    todo = [r["question_id"] for r in matrix(VERSION, product_id)["rows"] if r["text"] and not (r["branded"] or r["control"] or r["drafts"] or r["published"])
            and not (r["asked"] and r["mentioned"] == r["asked"])]
    got = write_many(product_id, todo[:min(count, WAITING - waiting)], fmt, user)["queued"]
    return {"queued": got, "text": f"排了 {len(got)} 篇，写好以后要审核" if got else "没有要写的问题：都写过了，或者次次都提到"}
