"""任务和排期：谁在几号前做什么。docs/31 §3.1。

任务只是给人看的安排，不会自己去写稿、发布。做没做完由人点，不从别的数据里猜。
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from pymongo.errors import DuplicateKeyError

from ..db import col
from ..utils.soft_delete import audit, live, now

KINDS = {"fact": "补资料", "write": "写稿", "page": "改页面", "publish": "发布", "collect": "采集", "other": "其他"}
STATUS = {"todo": "没开始", "doing": "在做", "done": "做完了", "dropped": "不做了"}
OPEN = ("todo", "doing")
FIELDS = ("title", "kind", "question_id", "assignee", "due", "note", "status")
DONE_SHOWN = 30
HIDE = {"_id": 0, "open_key": 0}


class NotYours(ValueError):
    """不是分给自己的任务，不能改。"""


def people(product_id: str) -> list[dict[str, str]]:
    """能做这个品牌的事的同事，不含客户。"""
    found = col("users").find(live({"role": {"$ne": "client"}, "$or": [{"role": "admin"}, {"products": product_id}]}))
    return sorted(({"username": u["username"], "role": u["role"]} for u in found), key=lambda u: u["username"])


def _check(product_id: str, new: dict[str, Any]) -> None:
    if "title" in new and not new["title"].strip():
        raise ValueError("写一下要做什么")
    if new.get("assignee") and new["assignee"] not in {p["username"] for p in people(product_id)}:
        raise ValueError(f"「{new['assignee']}」不能看这个品牌，先到「设置 › 成员」给权限")
    if new.get("question_id") and not col("questions").find_one(live({"question_id": new["question_id"], "product_id": product_id})):
        raise ValueError("题库里没有这个问题")
    if new.get("due"):
        date.fromisoformat(new["due"])


def _ensure_index() -> None:
    col("tasks").create_index("open_key", unique=True, sparse=True)


def _open_key(task: dict[str, Any]) -> str | None:
    """同一个品牌、同一个问题、同一类的事，没做完的只能有一条，由数据库保证。"""
    return f"{task['product_id']}:{task['question_id']}:{task['kind']}" if task.get("question_id") and task["status"] in OPEN else None


def _append(task: dict[str, Any], evidence: list[dict[str, Any]], user: dict[str, Any]) -> dict[str, Any]:
    """给没做完的那条补上新的依据，同一份依据只记一次。"""
    for e in evidence:
        if col("tasks").update_one({"task_id": task["task_id"], "evidence.key": {"$ne": e["key"]}}, {"$push": {"evidence": e}, "$set": {"updated_at": now()}}).modified_count:
            audit("task_changed", actor=user, target=task["task_id"], detail={"evidence_added": e["key"]})
    return {**col("tasks").find_one({"task_id": task["task_id"]}, HIDE), "reused": True}


def create(product_id: str, new: dict[str, Any], user: dict[str, Any], evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """同一个问题、同一类的事还没做完，就返回原来那条，不重复建，新的依据补在上面。"""
    _check(product_id, new)
    _ensure_index()
    if new.get("question_id"):
        same = {"product_id": product_id, "question_id": new["question_id"], "kind": new["kind"], "status": {"$in": OPEN}}
        if old := col("tasks").find_one(live(same)):
            return _append(old, evidence or [], user)
    doc = {"task_id": f"t-{uuid.uuid4().hex[:8]}", "product_id": product_id, **{k: new.get(k) or None for k in FIELDS},
           "title": new["title"].strip(), "status": "todo", "created_by": user["username"], "created_at": now(), "updated_at": now(), "done_at": None, "evidence": evidence or []}
    try:
        col("tasks").insert_one({**doc, **({"open_key": key} if (key := _open_key(doc)) else {})})
    except DuplicateKeyError:  # 两个人同时点的，晚到的用先建好的那条
        if old := col("tasks").find_one(live({"open_key": key})):
            return _append(old, evidence or [], user)
        raise ValueError("刚才没有建成，请再点一次") from None
    audit("task_created", actor=user, target=doc["task_id"], detail={k: doc[k] for k in ("product_id", "title", "kind", "assignee", "due")})
    return doc


def change(task: dict[str, Any], new: dict[str, Any], user: dict[str, Any], *, manager: bool) -> dict[str, Any]:
    """new 里只有要改的几项。不是安排任务的人，只能改分给自己的、或者还没分的，而且只能改状态和说明，或者认领。"""
    if not manager:
        mine = task.get("assignee") in (None, user["username"])
        if not mine or set(new) - {"status", "note", "assignee"} or new.get("assignee", user["username"]) not in (None, user["username"]):
            raise NotYours("只能改分给自己的任务；要换人、改日期，请找运营")
    _check(task["product_id"], new)
    upd = {k: (v or None) for k, v in new.items() if k in FIELDS}
    if "status" in upd and upd["status"] != task["status"]:
        upd["done_at"] = now() if upd["status"] not in OPEN else None
    _ensure_index()
    key = _open_key({**task, **upd})
    try:
        col("tasks").update_one({"task_id": task["task_id"]}, {"$set": {**upd, "updated_at": now(), **({"open_key": key} if key else {})}, **({} if key else {"$unset": {"open_key": ""}})})
    except DuplicateKeyError:
        raise ValueError("这个问题已经有一条同类的任务没做完，到那一条里改") from None
    audit("task_changed", actor=user, target=task["task_id"], detail={k: {"from": task.get(k), "to": upd[k]} for k in upd if k != "done_at"})
    return {**{k: v for k, v in task.items() if k not in HIDE}, **upd}


def board(product_id: str) -> dict[str, Any]:
    """没做完的全给，按日期排，没定日期的在后；做完的只给最近 30 条。scheduled 是定了日子发的稿，和任务排在同一张日历上。"""
    mine = {"product_id": product_id}
    todo = sorted(col("tasks").find(live({**mine, "status": {"$in": OPEN}}), HIDE), key=lambda t: (t["due"] or "9999", t["created_at"]))
    closed = list(col("tasks").find(live({**mine, "status": {"$nin": OPEN}}), HIDE).sort("done_at", -1).limit(DONE_SHOWN))
    ids = [t["question_id"] for t in [*todo, *closed] if t.get("question_id")]
    texts = {q["question_id"]: q.get("text") or "" for q in col("questions").find({**mine, "question_id": {"$in": ids}})}
    names = {a["account_id"]: a.get("name") for a in col("channel_accounts").find(mine)}
    scheduled = [{"task_id": t["task_id"], "title": t["content"]["title"], "account": names.get(t["account_id"]), "day": t["not_before"]}
                 for t in col("publish_tasks").find(live({**mine, "status": "waiting", "not_before": {"$nin": [None, ""]}}))]
    return {"tasks": [{**t, "question_text": texts.get(t.get("question_id"), "")} for t in [*todo, *closed]],
            "people": people(product_id), "kinds": KINDS, "status": STATUS, "scheduled": sorted(scheduled, key=lambda s: s["day"])}
