"""自己改写稿要求（docs/08 §3.7）：每个品牌、每种稿型可以有自己的一份，存一版试写一次，满意了再用上，随时能换回来。

能改的只有两段：定提纲时怎么想（plan）、写的时候怎么写（write）。写法的 12 条规矩、程序检查、挑毛病、两人审核、字数上下限和最后一段的作者说明都不在里面，
改不掉；自己写的和那些冲突时，以那些为准。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from pymongo import ReturnDocument

from ..db import col
from ..jobs.store import LEASE, JobError
from ..llm import usage
from ..llm.client import complete_json, last_model
from ..publish.accounts import BadInput
from ..utils.soft_delete import audit, live
from . import writer
from .formats import FORMATS
from .verifier import verify_draft
from .voice import voice_of

PLAN_MAX, WRITE_MAX, KEPT = 500, 1500, 30
HIDE = {"_id": 0, "lease_owner": 0, "lease_until": 0}
TRYING = ("queued", "running")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def in_use(product_id: str | None, fmt: str) -> dict[str, Any] | None:
    """现在用的是哪一版；用系统自带的时返回 None。"""
    return col("writing_recipes").find_one(live({"product_id": product_id, "format": fmt, "in_use": True}), HIDE)


def _versions(product_id: str, fmt: str) -> list[dict[str, Any]]:
    return list(col("writing_recipes").find(live({"product_id": product_id, "format": fmt}), HIDE).sort("no", -1).limit(KEPT))


def board(product_id: str) -> dict[str, Any]:
    questions = [{"question_id": q["question_id"], "text": q.get("text") or ""}
                 for q in col("questions").find(live({"product_id": product_id, "question_set_version": "formal", "frozen": True})).sort("_id", 1)]
    return {"formats": [{"id": k, "label": f.label, "where": f.where, "chars": f.chars, "own": {"plan": f.plan, "write": f.write}, "versions": _versions(product_id, k)}
                        for k, f in FORMATS.items()],
            "questions": questions, "plan_max": PLAN_MAX, "write_max": WRITE_MAX, "blocked": usage.blocked()}


def save(product_id: str, fmt: str, plan: str, write: str, note: str, user: dict[str, Any]) -> dict[str, Any]:
    """存成新的一版，先不用上。和上一版一样就返回那一版。"""
    plan, write = plan.strip(), write.strip()
    if not plan or not write:
        raise BadInput("两段要求都要写")
    if len(plan) > PLAN_MAX or len(write) > WRITE_MAX:
        raise BadInput(f"定提纲的要求最多 {PLAN_MAX} 个字，写稿的要求最多 {WRITE_MAX} 个字")
    if (plan, write) == (FORMATS[fmt].plan, FORMATS[fmt].write):
        raise BadInput("和系统自带的一样，没有要存的")
    last = next(iter(_versions(product_id, fmt)), None)
    if last and (last["plan"], last["write"]) == (plan, write):
        return last
    # 删掉的也算，编号不重复
    newest = col("writing_recipes").find_one({"product_id": product_id, "format": fmt}, sort=[("no", -1)])
    doc = {"recipe_id": f"wr-{uuid.uuid4().hex[:8]}", "product_id": product_id, "format": fmt, "no": (newest or {}).get("no", 0) + 1, "plan": plan, "write": write, "note": note.strip(),
           "in_use": False, "trial": None, "created_by": user["username"], "created_at": _now()}
    col("writing_recipes").insert_one(dict(doc))
    audit("recipe_saved", actor=user, target=doc["recipe_id"], detail={"format": fmt, "no": doc["no"]})
    return doc


def use(product_id: str, fmt: str, recipe_id: str | None, user: dict[str, Any]) -> None:
    """换成哪一版；recipe_id 为 None 是换回系统自带的。只管以后写的稿，已经写好的不变。"""
    mine = {"product_id": product_id, "format": fmt}
    if recipe_id and not col("writing_recipes").find_one(live({**mine, "recipe_id": recipe_id})):
        raise BadInput("没有这一版")
    if recipe_id:  # 先开新的再关旧的：中间断了，最多两版都开着，取到的都是人写过的
        col("writing_recipes").update_one({"recipe_id": recipe_id}, {"$set": {"in_use": True, "used_at": _now(), "used_by": user["username"]}})
    col("writing_recipes").update_many({**mine, "recipe_id": {"$ne": recipe_id}, "in_use": True}, {"$set": {"in_use": False}})
    audit("recipe_used", actor=user, target=recipe_id or fmt, detail={"product_id": product_id, "format": fmt})


# ---- 试写 ----

def ask_trial(recipe: dict[str, Any], question_id: str, user: dict[str, Any]) -> None:
    """排队试写一篇。写出来的只放在这一版下面，不进稿件，不能发布。"""
    from .generator import pick_facts
    q = col("questions").find_one(live({"question_id": question_id, "product_id": recipe["product_id"]}))
    if not q:
        raise BadInput("题库里没有这个问题")
    if not pick_facts(q.get("text") or "", recipe["product_id"])[0]:
        raise JobError("知识库里没有能用的资料，请先补事实")
    trial = {"status": "queued", "question_id": question_id, "question": q.get("text") or "", "asked_by": user["username"], "asked_at": _now()}
    if not col("writing_recipes").update_one({"recipe_id": recipe["recipe_id"], "trial.status": {"$nin": TRYING}}, {"$set": {"trial": trial}}).matched_count:
        raise JobError("这一版正在试写，写完再来")
    audit("recipe_tried", actor=user, target=recipe["recipe_id"], detail={"question_id": question_id})


def _before(product_id: str, question_id: str, fmt: str) -> dict[str, Any] | None:
    """同一个问题以前写成的那篇，拿来对着看。"""
    d = col("content_drafts").find_one(live({"product_id": product_id, "question_id": question_id, "format": fmt, "status": "approved"}), sort=[("created_at", -1)])
    return {**{k: d.get(k) for k in ("title", "summary", "body_paragraphs")}, "version": d.get("prompt_version")} if d else None


def _try(r: dict[str, Any]) -> dict[str, Any]:
    """提纲、写、检查、挑毛病各一次，不按意见改：要看的就是照这份要求第一遍写成什么样。不动缺资料清单。"""
    from .generator import pick_facts, rivals
    pid, fmt, t = r["product_id"], r["format"], r["trial"]
    product = col("products").find_one({"product_id": pid}) or {}
    facts, _ = pick_facts(t["question"], pid)
    voice = voice_of(pid)
    brief = writer.Brief(t["question"], product.get("name") or "", product.get("category") or "", fmt, "", facts, own=(r["plan"], r["write"]), **voice)
    outline = writer.plan(brief, complete_json)
    if not outline["can_answer"]:
        return {"status": "failed", "reasons": ["现有资料答不了这个问题，换一个问题试：还缺" + "、".join(m["need"] for m in outline["missing"])]}
    text = writer.write(brief, outline, complete_json)
    used = [f for f in facts if f["fact_id"] in outline["fact_ids"]]
    _, rules = verify_draft({**text, "used_fact_ids": [f["fact_id"] for f in used], "format": fmt, "question_text": t["question"], "entity": brief.brand}, used,
                            rivals=rivals(pid), avoid=voice["avoid"])
    must, advice = writer.critique(brief, text, complete_json)
    return {"status": "done", "text": text, "problems": rules + [(f"「{p['quote']}」" if p.get("quote") else "") + p["why"] for p in must], "advice": advice,
            "before": _before(pid, t["question_id"], fmt), "model": last_model()}


def work_once(worker: str) -> bool:
    """试写最早排队的一篇，返回有没有做事。"""
    if usage.blocked():
        return False
    r = col("writing_recipes").find_one_and_update(
        live({"$or": [{"trial.status": "queued"}, {"trial.status": "running", "lease_until": {"$lt": _now()}}]}),
        {"$set": {"trial.status": "running", "lease_owner": worker, "lease_until": _now() + LEASE}}, sort=[("trial.asked_at", 1)], return_document=ReturnDocument.AFTER)
    if not r:
        return False
    try:
        with usage.about("try", r["product_id"]):
            out = _try(r)
    except writer.StepFailed as exc:
        out = {"status": "failed", "reasons": [str(exc)]}
    except Exception as exc:  # noqa: BLE001  # 不能停在「在写」
        print(f"[try] {r['recipe_id']}: {type(exc).__name__}: {str(exc)[:200]}")
        out = {"status": "failed", "reasons": [f"试写时程序出错（{type(exc).__name__}），请再试一次，还是不行就找技术同事"]}
    col("writing_recipes").update_one({"recipe_id": r["recipe_id"], "lease_owner": worker},
                                      {"$set": {f"trial.{k}": v for k, v in {**out, "at": _now()}.items()}, "$unset": {"lease_owner": "", "lease_until": ""}})
    return True
