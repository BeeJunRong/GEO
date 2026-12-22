"""矛盾复核队列：打分判出的每条「矛盾」等人看过，客户版报表才写（docs/23）。

一条是「某个回答里的一条说法」对「某条事实当时的内容」，编号由这些算出来。所以重新打分不会重复进，
说法和事实都没变时人工结论还在；说法换了意思，或事实改过之后再判出来的，是新的一条。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ..db import col
from ..evalset.system import _place, _rivals_at
from ..facts.store import usable
from ..facts.versions import fingerprint
from ..scoring.claims import CONTRADICTED, ERROR_TYPES, parse_triples
from ..scoring.quantities import normalize
from ..scoring.r4 import NAMELESS
from ..utils.snapshots import valid_snapshots
from ..utils.soft_delete import audit, live, now

RESULTS = ("said_wrong", "not_wrong", "fact_wrong")  # 确实说错了、没说错、是事实库该改
STATUSES = ("pending", "waiting", "done", "closed")
ERROR_NAMES = {"factual": "和事实不符", "outdated": "说的是旧情况", "confusion": "和别的产品或品牌弄混了",
               "overclaim": "夸大效果", "bad_comparison": "比较不成立", "fabricated": "没有的事"}


class NotReviewable(ValueError):
    """这条已经不用看了：重新打分后没了，或者事实后来改过。"""


def sync(snapshot: dict[str, Any], doc: dict[str, Any], facts: list[dict[str, Any]]) -> None:
    """一个回答打完分后更新队列：判出来的矛盾进来，这次判下来不是矛盾的关掉。给 acc_items 补上 review_id 和原文位置 start。

    snapshot 要带上这次打分找到的 mention_spans：同样的话竞品也说过时，靠它认出哪一处说的是我们。
    """
    if doc["acc_status"] != "ok":  # 没抽出说法，不等于没有矛盾
        return
    by_id = {f.get("fact_id"): f for f in facts}
    answer, ours = snapshot["raw_answer_full"], snapshot.get("mention_spans") or []
    brand_at, rivals_at = [m["start"] for m in ours], _rivals_at(doc, answer, [doc["brand_word"], *(m["text"] for m in ours)])
    seen, used = [], set()
    for item in doc["acc_items"]:
        item["start"], end = _place(item["span"], answer, brand_at, used, rivals_at) if item["span"] in answer else (-1, -1)
        used.add((item["span"], item["start"]))
        if end > 0:
            item["span"] = answer[item["start"]:end]
        if item["verdict"] != CONTRADICTED:
            continue
        fact = by_id.get(item["fact_id"]) or {}
        mark = fingerprint(fact)
        key = [str(snapshot["_id"]), item["category"], normalize(item["span"]), _meaning(item["claim"], doc["brand_word"]), item["fact_id"], mark]
        rid = "rq-" + hashlib.sha1(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:16]
        # 片段长一点短一点、换了类别，说的还是同一件事：接着用人工判过的那一条，不然要重判一遍，报表里也会列两次
        judged = [e for e in col("review_queue").find({"snapshot_id": snapshot["_id"], "fact_id": item["fact_id"], "fact_mark": mark,
                                                       "decision": {"$ne": None}}) if _same_place(e, item, answer) and _same_meaning(e, item, doc)]
        if judged and rid not in {e["_id"] for e in judged}:
            rid = judged[0]["_id"]
        item["review_id"] = rid
        seen.append(rid)
        col("review_queue").update_one({"_id": rid}, {
            "$set": {"product_id": doc["product_id"], "snapshot_id": snapshot["_id"], "open": True, "updated_at": now(),
                     "question_set_version": snapshot.get("question_set_version"), "platform": snapshot.get("platform"),
                     "collect_round": snapshot.get("collect_round") or 1, "fact_mark": mark,
                     "fact": fact.get("fact"), "source_url": fact.get("source_url"),
                     **{k: item[k] for k in ("category", "claim", "span", "start", "error_type", "method", "basis", "fact_id")}},
            "$setOnInsert": {"decision": None, "created_at": now()}}, upsert=True)
    gone = [e["_id"] for e in col("review_queue").find({"snapshot_id": snapshot["_id"], "_id": {"$nin": seen}, "open": True})
            if not (ours and e["span"] in answer and fingerprint(by_id.get(e["fact_id"])) == e["fact_mark"] and _not_judged(e, doc, answer))]
    col("review_queue").update_many({"_id": {"$in": gone}}, {"$set": {"open": False, "updated_at": now()}})


def _not_judged(entry: dict[str, Any], doc: dict[str, Any], answer: str) -> bool:
    """以前判为矛盾的这一条，这次没有改判，不能当成「没说错」关掉。多半是没有真正判：没交给模型，模型回的不能用，
    退回的片段没说是谁，或者抽取时漏列了、换了说法。漏列的只留人确认过说错的，其余的照旧关掉，不然队列里全是找不回来的旧说法。"""
    here = [i for i in doc["acc_items"] if _same_place(entry, i, answer)]
    same = [i for i in here if _same_meaning(entry, i, doc)]
    by_model = entry["method"] == "llm"
    # 规则每次都会判，查不到也是判过；模型那边没有结果，是没问或者回的不能用
    judged = [i for i in same if i["basis"] != NAMELESS and (i["method"] != "none" or not by_model)]
    if (entry["decision"] or {}).get("result") == "said_wrong":
        # 旁边的说法判过了不算。还是矛盾、只是对照了另一条资料的，也不是改判
        return not judged or any(i["verdict"] == CONTRADICTED for i in judged)
    if same:
        return not judged
    near = [i for i in here if i["category"] == entry["category"]]
    if by_model:
        return doc.get("claim_llm") == "off" or bool(near) and all(i["method"] == "none" for i in near)
    return any(i["basis"] == NAMELESS for i in near)


def _same_place(entry: dict[str, Any], item: dict[str, Any], answer: str) -> bool:
    """引用的是不是同一处。模型每次取的片段不一样，长一点短一点、错开一截都算。"""
    x, y = normalize(entry["span"]), normalize(item["span"])
    a, b = _find(answer, entry["span"], entry["start"]), item["start"]
    return x in y or y in x or a >= 0 and max(a, b) < min(a + len(entry["span"]), b + len(item["span"]))


def _same_meaning(a: dict[str, Any], b: dict[str, Any], doc: dict[str, Any]) -> bool:
    return _meaning(a["claim"], doc["brand_word"]) == _meaning(b["claim"], doc["brand_word"])


def _meaning(claim: str, brand: str) -> list[list[Any]]:
    """说的是谁、哪方面、是什么。同一段原文可以拆出几条说法；模型换个说法，意思没变就还是同一条。"""
    return [[t.subject, t.attribute, t.value, t.unit, t.polarity, sorted(t.scope), t.rest] for t in parse_triples(claim, brand)]


def _find(answer: str, span: str, start: int) -> int:
    """那句话在哪里。回答重新采集过，原来的位置可能不对了；整句都没有时是 -1。"""
    return start if answer.startswith(span, start) else answer.find(span)


def entries(query: dict[str, Any]) -> list[dict[str, Any]]:
    """队列里的条目，带上问题、回答和现在的状态。回答或问题已经删掉的不列。

    current：最近一次打分没有改判，事实没改过，那句话也还在回答里。人工结论只有这时才能给客户看。
    """
    docs = list(col("review_queue").find(live(query)).sort([("collect_round", -1), ("created_at", 1), ("_id", 1)]))
    snaps = {s["_id"]: (s, q) for s, q in valid_snapshots({"_id": {"$in": [d["snapshot_id"] for d in docs]}})}
    facts = {f["fact_id"]: f for f in col("brand_facts").find(live({"fact_id": {"$in": [d["fact_id"] for d in docs]}}))}
    out = []
    for d in docs:
        rid = d.pop("_id")
        if d["snapshot_id"] not in snaps:
            continue
        snap, question = snaps[d["snapshot_id"]]
        fact, at = facts.get(d["fact_id"]), _find(snap["raw_answer_full"], d["span"], d["start"])
        same = bool(fact) and usable(fact) and fingerprint(fact) == d["fact_mark"] and at >= 0
        status = "waiting" if d["open"] and not same else "done" if d["decision"] else "pending" if d["open"] else "closed"
        out.append({**d, "review_id": rid, "start": at, "status": status, "current": d["open"] and same,
                    "question_id": snap.get("question_id"), "question": (question or {}).get("text") or "",
                    "answer": snap["raw_answer_full"]})
    return out


def decide(review_id: str, result: str, actor: dict[str, Any], error_type: str | None = None, note: str = "") -> None:
    """记下人工结论。error_type 不填就用系统判的。"""
    if result not in RESULTS or error_type and error_type not in ERROR_TYPES:
        raise ValueError("没有这个选项")
    [entry] = entries({"_id": review_id}) or [None]
    if not entry or not entry["current"]:
        raise NotReviewable("这条已经不用复核了：重新打分后没有了，或者对应的事实改过。请刷新页面")
    old = entry["decision"]
    col("review_queue").update_one({"_id": review_id}, {"$set": {"decision": {
        "result": result, "error_type": (error_type or entry["error_type"]) if result == "said_wrong" else None,
        "note": note.strip(), "by": actor["username"], "at": now()}}})
    audit("contradiction_reviewed", actor=actor, target=review_id,
          detail={"result": result, "before": old and old["result"], "fact_id": entry["fact_id"]})


def sentence(answer: str, span: str, start: int) -> str:
    """那句话所在的整句原文，去掉加粗、标题这些排版符号。太长时只留前后一段。"""
    at = _find(answer, span, start)
    if at < 0:
        return span
    ends = "。！？!?\n"
    start = max((answer.rfind(c, 0, at) for c in ends), default=-1) + 1
    stop = min((i for c in ends if (i := answer.find(c, at + len(span))) >= 0), default=len(answer) - 1) + 1
    if stop - start > 160:
        start, stop = max(start, at - 60), min(stop, at + len(span) + 60)
    return re.sub(r"[*#`]+", "", answer[start:stop]).strip()
