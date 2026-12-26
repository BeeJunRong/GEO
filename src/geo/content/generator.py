"""写稿：选材料、排队，由执行进程按固定的几步写完。缺关键事实不写，改两轮还不合格就停。docs/08 §3。

草稿本身就是任务，租约和采集任务一样用：queued → writing → approved / pending_fact / failed。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from ..alerts import send_alert
from ..db import col
from ..facts.store import usable_facts
from ..jobs.store import LEASE, JobError
from ..llm import usage
from ..llm.client import complete_json, last_model
from ..rag.index import rank
from ..utils.product_match import own, product_variants
from ..utils.soft_delete import live
from . import evidence, pictures, recipes, writer
from .formats import FORMATS
from .redlines import tips
from .review import UNREVIEWED
from .verifier import verify_draft
from .voice import voice_of

FACT_LIMIT, TEXT_LIMIT = 60, 8000  # 给定提纲这一步的事实：最多多少条、合计多少字
MAX_REVISE = 2                     # 最多按意见改几轮（M3-R2）
MAX_TRIES = 3                      # 断在半路最多重来几次
BUSY = ("queued", "writing")
FULL = "排队（这个月模型花费到上限了）"
STAGES = {"plan": "定提纲", "write": "写稿", "check": "检查和挑毛病", "revise": "按意见改", "pictures": "挑配图"}


class Stopped(Exception):
    """草稿被删了，或者被别的进程接手了，不要再往下写。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _brand_name(product_id: str) -> str:
    """产品即品牌：品牌名取产品名；查不到返回空串，不用别的品牌顶替。"""
    return str((col("products").find_one({"product_id": product_id}) or {}).get("name") or "")


def _question_text(gap: dict) -> str:
    """缺口对应的用户原问题；优先同一产品、同一问句集版本。"""
    docs = [q for q in col("questions").find(live({"question_id": gap.get("question_id")}))
            if q.get("product_id") in (gap.get("product_id"), None)]
    docs = [q for q in docs if q.get("question_set_version") == gap.get("question_set_version")] or docs
    return str(docs[0].get("text") or "").strip() if docs else ""


# ---- 材料 ----
def pick_facts(question: str, product_id: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """给定提纲挑的事实，和漏了多少。有冲突还没裁决的不知道哪条对，不用。

    不多就全给；多了先放检索排在前面的，再按录入先后补到上限。
    """
    every = usable_facts(product_id)
    facts = [f for f in every if not f.get("conflict_flag")]
    if len(facts) > FACT_LIMIT or sum(len(f["fact"]) for f in facts) > TEXT_LIMIT:
        found = [i for _, i in rank(question, [f"{f.get('entity', '')} {f['fact']}" for f in facts], FACT_LIMIT)]
        left, size = [], 0
        for f in (facts[i] for i in dict.fromkeys([*found, *range(len(facts))])):
            size += len(f["fact"])
            if len(left) == FACT_LIMIT or size > TEXT_LIMIT:
                break
            left.append(f)
        facts = left
    return facts, {"total": len(every), "given": len(facts), "conflicts": sum(bool(f.get("conflict_flag")) for f in every)}


def rivals(product_id: str) -> list[str]:
    """采到的回答里出现过的别的品牌名。事实和问题里都没有时，稿子里不能写。"""
    mine = [w.lower() for w in product_variants(col("products").find_one({"product_id": product_id}))]
    names = col("scores").distinct("dimensions.rank_pr.order", {"product_id": product_id})
    return [n for n in names if isinstance(n, str) and not any(n.lower() in w or w in n.lower() for w in mine)]


# ---- 排队 ----
def _gap_for(gap_id: str | None, question_id: str | None, product_id: str) -> dict[str, Any]:
    """写哪个问题。给了问题就用它最近一次的缺口；还没诊断过的问题也能写。"""
    if not question_id:
        if gap := col("gap_reports").find_one(live({"report_id": gap_id, "product_id": own(product_id)})):
            return gap
        raise ValueError("缺口不存在")
    q = col("questions").find_one(live({"question_id": question_id, "product_id": own(product_id)}))
    if not q:
        raise ValueError("题库里没有这个问题")
    gaps = col("gap_reports").find(live({"question_id": question_id, "product_id": own(product_id)})).sort("created_at", -1).limit(1)
    return next(iter(gaps), None) or {"report_id": None, **{k: q.get(k) for k in ("question_id", "product_id", "question_set_version")}}


def queue_draft(gap_id: str | None, fmt: str = "qa", site: str = "", entity: str | None = None, *, product_id: str,
                actor: dict[str, Any] | None = None, question_id: str | None = None) -> dict[str, Any]:
    """排队写一篇。明摆着写不了的（没有问题、没有品牌名、一条事实都没有）直接说明，不排队。"""
    gap = _gap_for(gap_id, question_id, product_id)
    gap_id = gap["report_id"]
    entity, question = entity or _brand_name(product_id), _question_text(gap)
    doc = {"draft_id": f"d-{uuid.uuid4().hex[:8]}", "gap_id": gap_id, "entity": entity, "question_id": gap.get("question_id"),
           "question_text": question, "product_id": product_id, "format": fmt, "site": site, "prompt_version": FORMATS[fmt].version,
           "status": "queued", "stage": "排队", "round": 0, "steps": [], "tries": 0, "last_reasons": [],
           "created_at": _now(), "created_by": (actor or {}).get("username")}
    reason, why = (("no question", "找不到这个缺口对应的问题，没法围绕问题写") if not question
                   else ("no brand", f"产品 {product_id} 不存在或没有名称") if not entity
                   else ("no facts", "知识库里没有能用的资料，请先补事实") if not pick_facts(question, product_id)[0] else ("", ""))
    if reason:
        doc.update(status="pending_fact", stage="", last_reasons=[why])
        if reason == "no facts":
            evidence.add(product_id, entity, f"能回答「{question}」的产品资料", "知识库里一条能用的事实都没有", source="draft",
                         gap=gap, question=question, fmt=fmt, site=site)
    else:
        doc["open_key"] = f"{product_id}:{gap.get('question_id')}:{fmt}"
    # 上次没写成的那一行接着用；写成的不动，重写出来的是新的一篇
    old = col("content_drafts").find_one(live({"product_id": product_id, "question_id": gap.get("question_id"), "format": fmt,
                                               "status": {"$in": ["pending_fact", "failed"]}}))
    try:
        if old:
            doc["draft_id"] = old["draft_id"]
            col("content_drafts").replace_one({"_id": old["_id"], "status": old["status"]}, doc)
        else:
            col("content_drafts").insert_one(doc)
    except DuplicateKeyError:
        raise JobError(f"这个问题的「{FORMATS[fmt].label}」正在写，写完再来") from None
    return {"status": doc["status"], "draft_id": doc["draft_id"], "reasons": [reason] if reason else [], "message": why}


def cancel_draft(draft_id: str) -> None:
    """删草稿前先停下，不占着这个问题和稿型。"""
    col("content_drafts").update_one({"draft_id": draft_id, "status": {"$in": BUSY}},
                                     {"$set": {"status": "failed", "stage": "", "last_reasons": ["还没写完就被删了"]},
                                      "$unset": {"open_key": "", "lease_owner": "", "lease_until": ""}})


# ---- 在后台写 ----
def _save(d: dict[str, Any], worker: str, change: dict[str, Any], step: dict[str, Any] | None = None) -> None:
    """写进草稿。不是自己在写的（被删、被接手）就停下。"""
    update: dict[str, Any] = {"$set": change}
    if step:
        update["$push"] = {"steps": {**step, "at": _now(), **({"model": m} if (m := last_model()) else {})}}
    if change.get("status"):
        update["$unset"] = {"open_key": "", "lease_owner": "", "lease_until": ""}
    if not col("content_drafts").update_one(live({"draft_id": d["draft_id"], "status": "writing", "lease_owner": worker}), update).matched_count:
        raise Stopped


def _end(d: dict[str, Any], worker: str, status: str, reasons: list[str], **more: Any) -> dict[str, Any]:
    _save(d, worker, {"status": status, "stage": "", "last_reasons": reasons, **more})
    return {"status": status, "draft_id": d["draft_id"], "reasons": reasons}


def _illustrated(d: dict[str, Any], worker: str, done: dict[str, Any]) -> dict[str, Any]:
    """给定稿的文字挑配图。图片库是空的就不问模型；没挑成也不影响稿子。"""
    pics = pictures.choices(d["product_id"], d["question_text"])
    if not pics:
        return done
    _save(d, worker, {"stage": STAGES["pictures"]})
    try:
        picked = writer.pick_pictures(done, [p["note"] for p in pics], pictures.PER_ARTICLE, complete_json)
    except writer.StepFailed:
        return {**done, "tips": [*done["tips"], "配图没有挑成，可以在下面自己选"]}
    images = pictures.placed([pics[n - 1] for n, _ in picked], [a for _, a in picked])
    _save(d, worker, {}, {"step": "pictures", "round": done["round"], "version": writer.PICTURES_VERSION, "out": {"looked": len(pics), "picked": images}})
    return {**done, "images": images} if images else done


def _write(d: dict[str, Any], worker: str) -> dict[str, Any]:
    pid, question, fmt = d["product_id"], d["question_text"], d["format"]
    product = col("products").find_one({"product_id": pid}) or {}
    site = col("site_profiles").find_one({"_id": d["site"]}) or {}
    facts, material = pick_facts(question, pid)
    voice, own = voice_of(pid), recipes.in_use(pid, fmt)
    how = f"{FORMATS[fmt].version}，自己改的第 {own['no']} 版" if own else FORMATS[fmt].version
    brief = writer.Brief(question, d["entity"], product.get("category") or "", fmt, site.get("name") or "", facts, evidence.known(pid),
                         own=(own["plan"], own["write"]) if own else None, **voice)
    gap = {"report_id": d["gap_id"], "question_id": d["question_id"]}

    def begin(step: str, n: int = 0) -> None:
        _save(d, worker, {"stage": STAGES[step] + (f"（第 {n} 轮）" if n else "")})

    # 接手别人写到一半的，从头来，旧的步骤不要
    _save(d, worker, {"stage": STAGES["plan"], "round": 0, "steps": [], "material": material, "prompt_version": how})
    outline = writer.plan(brief, complete_json)
    _save(d, worker, {}, {"step": "plan", "round": 0, "version": writer.PLAN_VERSION, "out": outline})
    evidence.resolve(pid, question_id=d["question_id"], source={"$in": ["draft", None]}, format={"$in": [fmt, None]})
    for m in outline["missing"]:
        evidence.add(pid, d["entity"], m["need"], m["why"], source="draft", gap=gap, question=question, fmt=fmt, site=d["site"])
    if not outline["can_answer"]:
        return _end(d, worker, "pending_fact", [f"现有资料答不了这个问题，还缺：{m['need']}" + (f"（{m['why']}）" if m["why"] else "")
                                                for m in outline["missing"]])
    begin("write")
    text, others = writer.write(brief, outline, complete_json), rivals(pid)
    done: dict[str, Any] | None = None  # 没有毛病的一版
    for n in range(MAX_REVISE + 1):
        _save(d, worker, {"round": n, "stage": STAGES["check"]}, {"step": "revise" if n else "write", "round": n, "out": text,
                          "version": writer.REVISE_VERSION if n else how})
        used = [f for f in facts if f["fact_id"] in outline["fact_ids"]]
        content = {**text, "used_fact_ids": [f["fact_id"] for f in used],
                   "source_urls": sorted({f["source_url"] for f in used if f.get("source_url")})}
        _, rules = verify_draft({**content, "format": fmt, "question_text": question, "entity": d["entity"]}, used, rivals=others, avoid=voice["avoid"])
        must, advice = writer.critique(brief, text, complete_json)
        if n:  # 漏了哪条事实只在第一版说一次，不然每一轮都能再想起一条，永远改不完
            advice += [p["why"] for p in must if p.get("fact_id")]
            must = [p for p in must if not p.get("fact_id")]
        _save(d, worker, {}, {"step": "check", "round": n, "version": writer.REVIEW_VERSION, "out": {"rules": rules, "critic": must, "advice": advice}})
        problems = [{"why": r} for r in rules] + must
        if not problems:
            label = [f"{site['name']}要求标明广告：{site['ad_label']}"] if site.get("ad_label") else []
            done = {**content, "round": n, "tips": label + tips("\n".join([text["title"], text["summary"], *text["body_paragraphs"]]), used) + advice}
        if done and (n or not advice):  # 第一版只是有句子别扭，改一次；改出新毛病就用回原来那版
            return _end(d, worker, "approved", [], **_illustrated(d, worker, done), **UNREVIEWED, fact_check_status="pass", absolutism_check="pass")
        if n == MAX_REVISE:
            return _end(d, worker, "failed", [(f"「{p['quote']}」" if p.get("quote") else "") + p["why"] for p in problems])
        outline["fact_ids"] += [p["fact_id"] for p in must if p.get("fact_id") and p["fact_id"] not in outline["fact_ids"]]
        begin("revise", n + 1)
        text = writer.revise(brief, outline, text, problems + [{"why": a} for a in advice], complete_json)
    raise AssertionError("走不到这里")


def run_draft(d: dict[str, Any], worker: str) -> dict[str, Any]:
    """写完一篇，返回结果。出了没想到的错也要有个说法，不能停在「写作中」。"""
    try:
        if d["tries"] > MAX_TRIES:
            return _end(d, worker, "failed", [f"写的时候断了 {MAX_TRIES} 次，没有写成。请再写一次，还是不行就找技术同事看执行进程"])
        with usage.about("write", d["product_id"]):
            return _write(d, worker)
    except writer.StepFailed as exc:
        return _end(d, worker, "failed", [str(exc)])
    except (Stopped, PyMongoError):
        raise  # 数据库断了，等租约过期再接着写
    except Exception as exc:  # noqa: BLE001
        print(f"[write] {d['draft_id']}: {type(exc).__name__}: {str(exc)[:200]}")
        return _end(d, worker, "failed", [f"写稿时程序出错（{type(exc).__name__}），请再写一次，还是不行就找技术同事"])


def _claim(worker: str, **which: Any) -> dict[str, Any] | None:
    return col("content_drafts").find_one_and_update(
        live({**which, "$or": [{"status": "queued"}, {"status": "writing", "lease_until": {"$lt": _now()}}]}),
        {"$set": {"status": "writing", "lease_owner": worker, "lease_until": _now() + LEASE}, "$inc": {"tries": 1}},
        sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)


def work_once(worker: str) -> bool:
    """写最早排队的一篇，返回有没有做事。模型花费到了上限就先不领，不然一篇篇都会写失败。"""
    if why := usage.blocked():
        if col("content_drafts").update_many({"status": "queued", "stage": {"$ne": FULL}}, {"$set": {"stage": FULL}}).modified_count:
            send_alert("model_cap", "这个月模型花费到上限，写稿先停下了", why)
        return False
    if not (d := _claim(worker)):
        return False
    try:
        r = run_draft(d, worker)
        print(f"[write] {d['draft_id']} {r['status']}")
    except Stopped:
        print(f"[write] {d['draft_id']} 已经删了或者换了进程，不写了")
    return True


def generate_for_gap(gap_id: str, fmt: str = "qa", site: str = "", entity: str | None = None, *, product_id: str) -> dict[str, Any]:
    """命令行用：排队后就在当前进程里写完。"""
    from ..jobs.worker import heartbeat
    res = queue_draft(gap_id, fmt, site, entity, product_id=product_id)
    if res["status"] != "queued":
        return res
    with heartbeat() as worker:
        d = _claim(worker, draft_id=res["draft_id"])
        return run_draft(d, worker) if d else {**res, "message": "别的执行进程已经在写了"}
