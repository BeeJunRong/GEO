"""客户留言：官网上放一张表，读者留下联系方式，我们看到是哪篇文章带来的（docs/32 §1）。

留言里有联系方式，是个人信息：读者点了同意才收；只有管理员和运营能看；过了保存天数自动抹掉姓名、联系方式和内容，只留时间和来自哪篇，好算数。
抹掉就是真的没有了，不进回收站。日志、告警里都不写留言的内容。
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit

from ..db import col
from ..publish.accounts import BadInput, PublishError
from ..publish.platforms.base import is_web
from ..utils.soft_delete import audit, live, soft_delete

STATUS = {"new": "新的", "doing": "在跟进", "won": "谈成了", "lost": "没谈成", "junk": "无效"}
KEEP_DAYS = (30, 90, 180, 365)
MOST_FORMS, SHOWN = 10, 500
BURST, BURST_IN, PER_DAY = 30, timedelta(minutes=10), 300  # 一张表多久最多收几条，防有人乱灌
LIMITS = {"name": 40, "contact": 100, "message": 1000}
PERSONAL = {"name": "", "contact": "", "message": "", "note": ""}
ID = "lf-"
PATH = "/api/form"


class TooMany(ValueError):
    """这张表短时间里收得太多了。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- 表单 ----

def _clean(new: dict[str, Any]) -> dict[str, Any]:
    out = {k: v.strip() if isinstance(v, str) else v for k, v in new.items()}
    for k, what in (("title", "标题"), ("owner", "公司名称"), ("contact", "你们的联系方式")):
        if k in out and not out[k]:
            raise BadInput(f"{what}要填，读者留言前看得到")
    if "public_url" in out:
        out["public_url"] = out["public_url"].rstrip("/")
        u = urlsplit(out["public_url"])
        if not is_web(out["public_url"]) or u.path or u.query:
            raise BadInput("本系统的公网地址只写到域名，例如 https://geo.example.com")
    if "keep_days" in out and out["keep_days"] not in KEEP_DAYS:
        raise BadInput(f"保存天数只能选 {'、'.join(map(str, KEEP_DAYS))} 天")
    return out


def add_form(product_id: str, new: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    if col("lead_forms").count_documents(live({"product_id": product_id})) >= MOST_FORMS:
        raise PublishError(f"一个品牌最多 {MOST_FORMS} 张表，先删掉不用的")
    doc = {"form_id": f"{ID}{uuid.uuid4().hex[:10]}", "product_id": product_id, "key": secrets.token_urlsafe(9), "on": True, **_clean(new),
           "created_by": user["username"], "created_at": _now(), "deleted_at": None}
    col("lead_forms").insert_one(dict(doc))
    audit("lead_form_added", actor=user, target=doc["form_id"], detail={"title": doc["title"]})
    return doc


def change_form(form: dict[str, Any], new: dict[str, Any], user: dict[str, Any]) -> None:
    if not (change := _clean(new)):
        raise BadInput("没有要改的内容")
    col("lead_forms").update_one({"form_id": form["form_id"]}, {"$set": change})
    audit("lead_form_changed", actor=user, target=form["form_id"], detail={"fields": sorted(change)})


def drop_form(form: dict[str, Any], user: dict[str, Any]) -> None:
    """表删了就不再收，已经收到的留言还在。"""
    soft_delete("lead_forms", {"form_id": form["form_id"]}, actor=user, action="lead_form_deleted", target=form["form_id"])


def address(form: dict[str, Any], draft_id: str = "") -> str:
    """读者打开的网址。带上稿子编号，就知道留言是哪篇文章带来的。"""
    return f"{form['public_url']}{PATH}?{urlencode({'k': form['key'], **({'a': draft_id} if draft_id else {})})}"


def open_form(key: str) -> dict[str, Any] | None:
    f = col("lead_forms").find_one(live({"key": key, "on": True})) if key else None
    return f if f and col("products").find_one(live({"product_id": f["product_id"]})) else None


# ---- 附在官网文章后面 ----

def as_links(product_id: str) -> list[dict[str, Any]]:
    """能当成一条「相关阅读」附在文章后面的表。网址是本机的不行，读者打不开。"""
    from ..llm.client import is_local
    return [f for f in col("lead_forms").find(live({"product_id": product_id, "on": True})).sort("created_at", 1)
            if f["public_url"].startswith("https://") and not is_local(f["public_url"])]


# ---- 收留言 ----

def _source(product_id: str, draft_id: str) -> dict[str, Any]:
    """编号是网址里带来的，谁都能改，所以只认这个品牌自己发过的。"""
    if not re.fullmatch(r"[\w-]{1,64}", draft_id or ""):
        return {}
    r = col("publish_records").find_one(live({"product_id": product_id, "draft_id": draft_id}), sort=[("published_at", -1)])
    return {"draft_id": draft_id, "article": (r.get("content") or {}).get("title") or "", "article_url": r.get("published_url") or ""} if r else {}


def receive(form: dict[str, Any], given: dict[str, str], *, agreed: bool, trap: str, notice: str, draft_id: str = "", came_from: str = "") -> bool:
    """收一条，返回有没有新记下来。trap 是人看不见的空，填了的是机器，装作收下了。"""
    if trap.strip():
        return False
    got = {k: (given.get(k) or "").strip() for k in LIMITS}
    if any(len(v) > LIMITS[k] for k, v in got.items()):
        raise BadInput("long")
    if len(re.sub(r"\W", "", got["contact"])) < 5:
        raise BadInput("contact")
    if not agreed:
        raise BadInput("agree")
    now, mine = _now(), {"form_id": form["form_id"]}
    same = hashlib.sha256("\n".join([form["form_id"], *got.values()]).encode()).hexdigest()
    if col("leads").find_one({**mine, "same": same, "at": {"$gte": now - timedelta(days=1)}}):  # 连点两下，或者刷新重发
        return False
    if (col("leads").count_documents({**mine, "at": {"$gte": now - BURST_IN}}) >= BURST
            or col("leads").count_documents({**mine, "at": {"$gte": now - timedelta(days=1)}}) >= PER_DAY):
        raise TooMany()
    col("leads").insert_one({
        "lead_id": f"ld-{uuid.uuid4().hex[:10]}", "product_id": form["product_id"], **mine, "form_title": form["title"], "at": now, "status": "new", **PERSONAL, **got, "same": same,
        "agreed_to": notice, "came_from": urlsplit(came_from).hostname or "" if came_from else "", **_source(form["product_id"], draft_id),
        "erase_at": now + timedelta(days=form["keep_days"]), "erased_at": None, "deleted_at": None})
    from .. import notify
    notify.send("lead_new", "有新的客户留言", "到「首页 › 留言」看")
    return True


# ---- 看和跟进 ----

def board(product_id: str) -> dict[str, Any]:
    mine = live({"product_id": product_id})
    forms = [{**{k: f[k] for k in ("form_id", "title", "intro", "owner", "contact", "public_url", "keep_days", "lang", "on")}, "url": address(f)}
             for f in col("lead_forms").find(mine).sort("created_at", 1)]
    fit = {f["form_id"] for f in as_links(product_id)}
    rows, by = [], {}
    for x in col("leads").find(mine, {"_id": 0, "same": 0}).sort("at", -1):
        if x["status"] != "junk":
            name = x.get("article") or (f"网站 {x['came_from']}" if x.get("came_from") else "直接打开的")
            one = by.setdefault(x.get("draft_id") or name, {"name": name, "url": x.get("article_url") or "", "n": 0, "won": 0})
            one["n"] += 1
            one["won"] += x["status"] == "won"
        if len(rows) < SHOWN:
            rows.append({**{k: x.get(k) or "" for k in ("lead_id", "status", "name", "contact", "message", "note", "article", "article_url", "came_from", "form_title", "handled_by")},
                         "at": x["at"], "erase_at": x["erase_at"], "erased": bool(x.get("erased_at"))})
    return {"forms": [{**f, "in_articles": f["form_id"] in fit} for f in forms], "leads": rows, "sources": sorted(by.values(), key=lambda s: (-s["won"], -s["n"])),
            "statuses": [{"key": k, "label": v} for k, v in STATUS.items()], "keep_days": list(KEEP_DAYS)}


def follow(lead: dict[str, Any], status: str | None, note: str | None, user: dict[str, Any]) -> None:
    change = {**({"status": status} if status else {}), **({"note": note.strip()} if note is not None else {})}
    if not change:
        raise BadInput("没有要改的内容")
    if lead.get("erased_at") and note is not None:
        raise PublishError("这条留言的内容已经抹掉了，不能再写备注")
    col("leads").update_one({"lead_id": lead["lead_id"]}, {"$set": {**change, "handled_by": user["username"], "handled_at": _now()}})
    audit("lead_changed", actor=user, target=lead["lead_id"], detail={"status": status, "note": note is not None})


def _wipe(query: dict[str, Any]) -> int:
    return col("leads").update_many({**query, "erased_at": None}, {"$set": {**PERSONAL, "same": "", "erased_at": _now()}}).modified_count


def erase(lead: dict[str, Any], user: dict[str, Any]) -> None:
    """读者要求删，或者不用留了。"""
    _wipe({"lead_id": lead["lead_id"]})
    audit("lead_erased", actor=user, target=lead["lead_id"])


def erase_old() -> int:
    """到了保存天数的抹掉。品牌在回收站里的也一样，不能因为删了品牌反而留得更久。"""
    return _wipe({"erase_at": {"$lte": _now()}})
