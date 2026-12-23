"""评论收进来、分类、配好回复，和人能做的几件事（docs/30 §2、§3、§5、§6）。

一条评论从头到尾是一份文档：原文、分类和依据、回复、谁发的、平台说了什么。
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..content.review import _marks
from ..db import col
from ..facts.store import usable_facts
from ..publish.accounts import BadInput, PublishError, _utc, is_web
from ..publish.platforms import PLATFORMS
from ..utils.product_match import product_name
from ..utils.soft_delete import audit, live
from . import answers, auto, judge, kinds, mask, rules
from .kinds import AUTO, CLICK, HUMAN, KINDS

STATUS = {"new": "等分类", "ready": "写好了，等人点", "sending": "正在发", "human": "转人工", "failed": "没发成", "unknown": "结果不明",
          "replied": "已回", "ignored": "不回", "closed": "处理完了"}
TABS = {"now": ("human", "failed", "unknown"), "wait": ("new", "ready", "sending"), "done": ("replied", "ignored", "closed")}
PASTE_MAX, TEXT_MAX = 100, 2000
JUDGE_LEASE = timedelta(minutes=10)

# 人能选什么：结果 -> (哪些状态下能选, 选了变成什么)
CHOICES: dict[str, tuple[tuple[str, ...], str]] = {
    "replied": (("ready", "unknown"), "replied"),
    "not_sent": (("unknown",), "ready"),
    "ignored": (("ready",), "ignored"),
    "human": (("ready", "failed", "ignored"), "human"),
    "again": (("human", "failed"), "new"),
    "closed": (("human", "failed"), "closed"),
    "wrong": (("replied",), "replied"),
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_indexes() -> None:
    col("comments").create_index([("account_id", 1), ("key", 1)], unique=True)
    col("comments").create_index([("product_id", 1), ("status", 1)])
    col("comment_posts").create_index([("account_id", 1), ("key", 1)], unique=True)


def _sha(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:24]


# ---- 收进来 ----

def post_of(account: dict[str, Any], title: str, url: str = "", ref: dict[str, int] | None = None, day: str | None = None) -> dict[str, Any]:
    """评论在哪条内容下面。同一条只记一份。"""
    ensure_indexes()
    key = {"account_id": account["account_id"], "key": f"api:{ref['msg_data_id']}_{ref['index']}" if ref else f"paste:{_sha(title, url)}"}
    fresh = {"post_id": f"cp-{uuid.uuid4().hex[:8]}", "product_id": account["product_id"], "platform": account["platform"], "ref": ref, "day": day,
             "stopped": None, "created_at": now()}
    try:
        return col("comment_posts").find_one_and_update(key, {"$set": {"title": title, "url": url}, "$setOnInsert": fresh}, upsert=True,
                                                        return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:  # 别的进程刚写进去
        return col("comment_posts").find_one(key)


def add(account: dict[str, Any], post: dict[str, Any], items: Iterable[dict[str, Any]], source: str) -> dict[str, int]:
    """存一批评论，重复的跳过。个人信息先遮住再存；规则认得出要转人工的，当场就转。

    items: text，以及接口才有的 ref、author、at。
    """
    ensure_indexes()
    n = {"added": 0, "same": 0}
    for item in items:
        text, _ = mask.hide(item["text"].strip())
        aid, at = account["account_id"], item.get("at") or now()
        found = rules.check(text)
        doc = {"comment_id": f"cm-{uuid.uuid4().hex[:10]}", "key": f"api:{item['ref']}" if item.get("ref") else f"paste:{_sha(post['post_id'], item['text'].strip())}",
               "product_id": account["product_id"], "account_id": aid, "platform": account["platform"], "post_id": post["post_id"], "source": source,
               "platform_ref": item.get("ref"), "author": _sha(aid, item["author"]) if item.get("author") else None, "text": text, "at": at, "created_at": now(),
               "status": "new", "type": None, "level": None, "why": [], "found": [list(f) for f in found], "reply": None, "auto_ok": False, "reason": "",
               "due_at": None, "sent_by": None, "sent_at": None, "auto": False, "platform_says": "", "updated_at": now()}
        if any(KINDS[t].level == HUMAN for t, _ in found):
            doc |= _sorted(doc, *judge.decide(found, None))
        try:
            col("comments").insert_one(doc)
        except DuplicateKeyError:
            n["same"] += 1
            continue
        n["added"] += 1
        if any(t == "order_ai" for t, _ in found):
            kinds.tell(f"账号 {aid} 收到指挥 AI 的话", "评论里有写给 AI 的要求，没有照做，已经记下来")
        if doc["status"] == "human":
            _after_human(doc)
    return n


def paste(account: dict[str, Any], title: str, url: str, texts: list[str], user: dict[str, Any]) -> dict[str, int]:
    texts = [t.strip() for t in texts if t.strip()]
    if not title.strip():
        raise BadInput("写一下这些评论在哪条内容下面")
    if url.strip() and not is_web(url.strip()):
        raise BadInput("网址要以 http:// 或 https:// 开头")
    if not texts or len(texts) > PASTE_MAX:
        raise BadInput(f"一次粘贴 1 到 {PASTE_MAX} 条")
    if any(len(t) > TEXT_MAX for t in texts):
        raise BadInput(f"有一条超过 {TEXT_MAX} 字，看看是不是没有分行")
    done = add(account, post_of(account, title.strip()[:200], url.strip()), [{"text": t} for t in texts], "paste")
    audit("comments_pasted", actor=user, target=account["account_id"], detail=done)
    return done


def seen_reply(account: dict[str, Any], ref: int, text: str) -> None:
    """平台上这条已经有回复了：不再回。是我们发的那句，就把「结果不明」改成已回。"""
    for c in col("comments").find({"account_id": account["account_id"], "platform_ref": ref, "status": {"$in": ["new", "ready", "human", "failed", "unknown"]}}):
        ours = c["status"] == "unknown" and c["reply"] and c["reply"]["text"].strip() == text.strip()
        change = {"status": "replied", "reason": "读留言时看到已经回上了"} if ours else {"status": "closed", "reason": "平台上已经回过了"}
        _move(c, (c["status"],), change)


# ---- 分类、配回复 ----

def _sorted(c: dict[str, Any], kind: str, level: str, why: list[str]) -> dict[str, Any]:
    out = {"type": kind, "level": level, "why": why, "updated_at": now(),
           "due_at": c["created_at"] + timedelta(minutes=KINDS[kind].minutes) if KINDS[kind].minutes else None}
    return {**out, "status": "human", "reason": ""} if level == HUMAN else {**out, "status": "ignored", "reason": ""} if level == kinds.NONE else out


def _after_human(c: dict[str, Any]) -> None:
    """转人工以后：急的告警，严重的让这条内容停止自动回。"""
    k, aid = KINDS[c["type"]], c["account_id"]
    if k.minutes == 15:
        kinds.tell(f"评论 {c['comment_id']}：{k.label}", f"账号 {aid}，15 分钟内要有人看到")
    elif k.minutes == 60:
        kinds.tell(f"账号 {aid} 有评论要处理：{k.label}", "1 小时内要有人接手")
    if c["type"] in kinds.STOPS_POST:
        col("comment_posts").update_one({"post_id": c["post_id"], "stopped": None}, {"$set": {"stopped": {"reason": f"有「{k.label}」的评论", "at": now()}}})
    auto.check_stop(aid, c["post_id"])


def _reply(text: str, fact_ids: list[str], product_id: str, answer: dict[str, Any] | None = None) -> dict[str, Any]:
    """no 是第几次写：人看到的和要发的必须是同一次。"""
    return {"no": 1, "text": text, "by_ai": not answer, "answer_id": answer and answer["answer_id"], "answer_rev": answer and answer["rev"],
            "used_fact_ids": fact_ids, "fact_marks": _marks({"product_id": product_id, "used_fact_ids": fact_ids})}


def _prepare(c: dict[str, Any], kind: str, level: str, brands: list[str], post: dict[str, Any], brand: str) -> dict[str, Any]:
    """配回复。配不出来就转人工，写明原因。"""
    pid = c["product_id"]
    picked = judge.pick(c["text"], post["title"], answers.usable(pid, kind))
    if picked and not (why := rules.reply_problem(picked["text"], brands)):
        named = not picked["about"] or picked["about"].lower() in f"{post['title']} {c['text']}".lower()
        ok = level == AUTO and named and rules.plain_question(c["text"]) and not c.get("by_hand")
        return {"status": "ready", "reply": _reply(picked["text"], picked["used_fact_ids"], pid, picked), "auto_ok": ok, "reason": ""}
    if picked:
        return {"status": "human", "reason": f"标准答案不能用在这里：{why}"}
    if level != CLICK:
        return {"status": "human", "reason": "没有能直接用的标准答案"}
    made, why = judge.draft(c["text"], kind, brand, post["title"], brands, pid)
    if not made:
        return {"status": "human", "reason": f"没有标准答案；{why}"}
    return {"status": "ready", "reply": _reply(made["text"], made["used_fact_ids"], pid), "auto_ok": False, "reason": ""}


def _judge_one(c: dict[str, Any]) -> None:
    post = col("comment_posts").find_one({"post_id": c["post_id"]})
    brand = product_name(c["product_id"])
    found = rules.check(c["text"])
    said = None if any(KINDS[t].level == HUMAN for t, _ in found) else judge.classify(c["text"], brand, post["title"])
    kind, level, why = judge.decide(found, said)
    change = _sorted(c, kind, level, why)
    if "status" not in change:
        if auto.answered_lately(c):  # 自动回过一次又来问，不能再套答案
            change |= {"status": "human", "reason": "前面刚自动回过他一次，他又来问"}
        else:
            change |= _prepare(c, kind, level, (said or {}).get("brands", []), post, brand)
    saved = col("comments").find_one_and_update({"_id": c["_id"], "status": "new", "judging": c["judging"]}, {"$set": change, "$unset": {"judging": ""}},
                                                return_document=ReturnDocument.AFTER)
    if saved and saved["status"] == "human":
        _after_human(saved)


def sort_out(most: int = 10) -> bool:
    """给等分类的评论分类、配回复。一次最多做几条，好让读留言和发送也轮得到。"""
    n = 0
    while n < most:
        t = now()
        c = col("comments").find_one_and_update(
            live({"status": "new", "$or": [{"judging": None}, {"judging": {"$lt": t - JUDGE_LEASE}}]}),  # 做到一半进程没了的，过一会儿重做
            {"$set": {"judging": t}}, sort=[("created_at", 1)], return_document=ReturnDocument.AFTER)
        if not c:
            break
        n += 1
        _judge_one(c)
    return n > 0


# ---- 发之前再查 ----

def recheck(c: dict[str, Any]) -> str:
    """发之前再查一遍：答案还是不是这一版、审核和事实有没有变。可以发时返回空串。"""
    r = c["reply"]
    if not r:
        return "还没有写好回复"
    if r["answer_id"]:
        a = col("reply_answers").find_one(live({"answer_id": r["answer_id"], "product_id": c["product_id"]}))
        if not a or a["rev"] != r["answer_rev"] or a["text"] != r["text"]:
            return "标准答案改过、停用或者删掉了"
        if why := answers.block(a):
            return f"标准答案现在不能用：{why}"
        return rules.reply_problem(r["text"])
    if _marks({"product_id": c["product_id"], "used_fact_ids": r["used_fact_ids"]}) != r["fact_marks"]:
        return "引用的事实改过或者过期了"
    return judge.check(r["text"], r["used_fact_ids"], usable_facts(c["product_id"], fact_id={"$in": r["used_fact_ids"]}))


def _move(c: dict[str, Any], before: tuple[str, ...], change: dict[str, Any]) -> bool:
    return bool(col("comments").update_one({"_id": c["_id"], "status": {"$in": list(before)}}, {"$set": {**change, "updated_at": now()}}).modified_count)


def check_ready(c: dict[str, Any], account: dict[str, Any] | None, no: int | None = None) -> None:
    """人要发或者要复制之前。答案或事实变了的，直接转人工。"""
    if c["status"] not in ("ready", "failed"):
        raise PublishError(f"现在是「{STATUS[c['status']]}」，不能发")
    if not account or not account["enabled"]:
        raise PublishError("这个账号没有启用，请运营先启用")
    if why := recheck(c):
        _move(c, (c["status"],), {"status": "human", "reason": f"发之前又查了一遍：{why}"})
        raise PublishError(f"不能发，已经转人工：{why}")
    if no is not None and c["reply"]["no"] != no:
        raise PublishError("回复刚被改过，请刷新后重新看一遍")
    top = kinds.conf(account)["limits"]["click_per_day"]
    if auto.sent_since(account["account_id"], auto.today_start(now()), by_auto=False) >= top:
        raise PublishError(f"今天由人发的到了 {top} 条的上限，明天再发")


# ---- 人能做的 ----

def edit(c: dict[str, Any], no: int, text: str, user: dict[str, Any]) -> int:
    """改 AI 起草的。标准答案是审过的，不能在这里改。"""
    r, text = c["reply"], text.strip()
    if not r or c["status"] not in ("ready", "failed"):
        raise PublishError("现在没有能改的回复")
    if r["answer_id"]:
        raise PublishError("这是审过的标准答案，要原样用。要改就到标准答案里改，再重新审")
    facts = usable_facts(c["product_id"], fact_id={"$in": r["used_fact_ids"]})
    if why := judge.check(text, r["used_fact_ids"], facts):
        raise BadInput(f"没有保存：{why}")
    if not col("comments").update_one({"_id": c["_id"], "status": c["status"], "reply.no": no}, {"$set": {
            "reply.text": text, "reply.no": no + 1, "reply.edited_by": user["username"], "updated_at": now()}}).modified_count:
        raise PublishError("回复刚被改过，请刷新后重新看一遍")
    audit("comment_reply_edited", actor=user, target=c["comment_id"], detail={"no": no + 1})
    return no + 1


def set_result(c: dict[str, Any], result: str, note: str, user: dict[str, Any]) -> None:
    """人处理以后填。状态在这期间变了就不改。"""
    allowed, status = CHOICES[result]
    note = note.strip()
    if c["status"] not in allowed:
        raise PublishError(f"现在是「{STATUS[c['status']]}」，不能这么选")
    by_api = PLATFORMS[c["platform"]].reply_api and c["source"] == "api"
    change: dict[str, Any] = {"status": status, "reason": note}
    if result == "wrong":
        _wrong(c, note, user)
        change["wrong"] = {"by": user["username"], "at": now(), "note": note}
    elif result == "closed" and not note:
        raise PublishError("写一下是怎么处理的")
    elif result == "human":
        change |= {"type": c["type"] or "unsure", "due_at": now() + timedelta(minutes=kinds.DAY)}
    elif result == "again":
        change |= {"reply": None, "auto_ok": False, "by_hand": True, "judging": None}
    elif result == "replied" and c["status"] == "ready":
        if by_api:
            raise PublishError("这个平台要点「发送」，由系统发")
        check_ready(c, col("channel_accounts").find_one(live({"account_id": c["account_id"]})))
        change |= {"sent_by": user["username"], "sent_at": now(), "auto": False, "platform_says": "人在平台上回的"}
    if not _move(c, (c["status"],), change):
        raise PublishError("状态刚刚变了，请刷新后再看")
    audit("comment_result", actor=user, target=c["comment_id"], detail={"result": result, "before": c["status"], "note": note})


def _wrong(c: dict[str, Any], note: str, user: dict[str, Any]) -> None:
    """用户指出答错了：这条标准答案停用，要重新审。"""
    if not note:
        raise PublishError("写一下用户说哪里错了")
    a = c["reply"]["answer_id"] and col("reply_answers").find_one(live({"answer_id": c["reply"]["answer_id"]}))
    if a and a["rev"] == c["reply"]["answer_rev"]:  # 已经改过新的一版，就不用再停
        answers.stop(a, f"用户指出答错了：{note}", user)


# ---- 页面 ----

_SHOWN = ("comment_id", "account_id", "text", "source", "at", "status", "type", "level", "why", "due_at", "reason", "sent_by", "sent_at", "auto", "platform_says", "wrong")


def board(product_id: Any, tab: str, most: int = 200) -> dict[str, Any]:
    mine = live({"product_id": product_id})
    accs = {a["account_id"]: a for a in col("channel_accounts").find(mine).sort("created_at", 1)}
    posts = {p["post_id"]: p for p in col("comment_posts").find(mine)}
    count = {k: col("comments").count_documents({**mine, "status": {"$in": list(v)}}) for k, v in TABS.items()}
    # 急的在前；处理过的，新的在前
    order = ("updated_at", -1) if tab == "done" else ("due_at", 1)
    rows = col("comments").find({**mine, "status": {"$in": list(TABS[tab])}}).sort([order, ("created_at", 1)]).limit(most)
    on = {k for k, a in accs.items() if kinds.conf(a)["auto"]["on"]}
    items = []
    for c in rows:
        acc, p = accs.get(c["account_id"]), posts.get(c["post_id"]) or {}
        by_api = PLATFORMS[c["platform"]].reply_api and c["source"] == "api"
        items.append({**{k: c.get(k) for k in _SHOWN}, "status_label": STATUS[c["status"]], "type_label": KINDS[c["type"]].label if c["type"] else "",
                      "level_label": kinds.LEVELS[c["level"]] if c["level"] else "", "account": acc and acc["name"], "platform_label": PLATFORMS[c["platform"]].label,
                      "post": {"title": p.get("title"), "url": p.get("url")}, "can_send": by_api, "overdue": bool(c["due_at"]) and tab != "done" and _utc(c["due_at"]) < now(),
                      "reply": c["reply"] and {k: c["reply"].get(k) for k in ("no", "text", "by_ai", "answer_id", "answer_rev", "edited_by")},
                      "auto_wait": auto.block(c, acc, p) if c["auto_ok"] and c["status"] == "ready" and c["account_id"] in on else "",
                      "choices": [k for k, (allowed, _) in CHOICES.items() if c["status"] in allowed and not (k == "replied" and by_api and c["status"] == "ready")]})
    return {"accounts": [_account(a) for a in accs.values()], "counts": count, "items": items,
            "stopped_posts": [{"post_id": p["post_id"], "title": p["title"], "account": (accs.get(p["account_id"]) or {}).get("name"), **p["stopped"]}
                              for p in posts.values() if p["stopped"] and p["account_id"] in on],  # 没打开自动发送的，不用提
            "limit_fields": [{"key": k, "label": v.label, "low": v.low, "high": v.high, "default": v.default} for k, v in kinds.LIMITS.items()]}


def _account(a: dict[str, Any]) -> dict[str, Any]:
    p, c, start = PLATFORMS[a["platform"]], kinds.conf(a), auto.today_start(now())
    return {"account_id": a["account_id"], "name": a["name"], "platform_label": p.label, "enabled": a["enabled"], "reply_api": p.reply_api, **c,
            "duty": c["duty"] if c["duty"] and _utc(c["duty"]["until"]) > now() else None,
            "auto_today": auto.sent_since(a["account_id"], start, by_auto=True), "click_today": auto.sent_since(a["account_id"], start, by_auto=False)}
