"""链接库：发官网文章时，正文后面附上的「相关阅读」从这里选（docs/29 §12）。

审过的正文一个字不动，附哪几条由人在发布时选。只附在自己官网的文章后面，不发到客户账号的平台。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo.errors import DuplicateKeyError

from ..db import col
from ..diagnosis import fetch
from ..report.rivals import config
from ..report.sources import main_site
from ..utils.soft_delete import audit, live, soft_delete
from ..work import leads
from .accounts import BadInput, PublishError
from .platforms.base import is_web
from .records import standing

MAX_LINKS = 500      # 一个品牌最多登记多少条
MAX_WORDS = 20
PER_ARTICLE = 6      # 一篇最多附几条
AGAIN = timedelta(days=1)  # 多久再查一次能不能打开
POOL = "link_pool"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _id(product_id: str, url: str) -> str:
    """同一个品牌同一个网址只有一条，末尾的斜杠不算。"""
    return "lk-" + hashlib.sha256(f"{product_id} {url.rstrip('/')}".encode()).hexdigest()[:16]


def _words(items: list[str]) -> list[str]:
    words = list(dict.fromkeys(w.strip() for w in items if w.strip()))
    if len(words) > MAX_WORDS or any(len(w) > 30 for w in words):
        raise BadInput(f"关键词最多 {MAX_WORDS} 个，每个 30 字以内")
    return words


def look(url: str) -> dict[str, Any]:
    """能不能打开。只有网站明确说没有这一页才算打不开；挡了我们的、暂时连不上的，只说没查清。"""
    page = fetch.fetch_page(url)
    if page.status in (404, 410):
        return {"state": "dead", "why": f"网站返回 {page.status}", "checked_at": _now()}
    if page.error or (page.status or 0) >= 400:
        return {"state": "unsure", "why": page.error or f"网站返回 {page.status}", "checked_at": _now()}
    return {"state": "ok", "why": "", "checked_at": _now()}


def _insert(product_id: str, url: str, title: str, more: dict[str, Any]) -> dict[str, Any]:
    doc = {"link_id": _id(product_id, url), "product_id": product_id, "url": url, "title": title, "keywords": [], "enabled": True,
           "state": "unsure", "why": "还没有查", "checked_at": None, "created_at": _now(), "deleted_at": None, **more}
    col(POOL).insert_one({"_id": doc["link_id"], **doc})
    return doc


def add(product_id: str, url: str, title: str, keywords: list[str], user: dict[str, Any]) -> dict[str, Any]:
    url, title, words = url.strip(), title.strip(), _words(keywords)
    if not is_web(url):
        raise BadInput("网址要填读者能打开的，以 http:// 或 https:// 开头")
    if not title:
        raise BadInput("标题不能为空，读者看到的就是它")
    link_id = _id(product_id, url)
    old = col(POOL).find_one({"_id": link_id})
    if old and not old.get("deleted_at"):
        raise PublishError(f"这个网址已经有了：{old['title']}")
    if col(POOL).count_documents(live({"product_id": product_id})) >= MAX_LINKS:
        raise PublishError(f"最多登记 {MAX_LINKS} 条，先删掉不用的")
    if old:
        col(POOL).delete_one({"_id": link_id, "deleted_at": {"$ne": None}})
    try:
        doc = _insert(product_id, url, title, {"keywords": words, "created_by": user["username"], **look(url)})
    except DuplicateKeyError:
        raise PublishError("这个网址刚被别人加上了") from None
    audit("link_added", actor=user, target=link_id, detail={"url": url, "title": title, "keywords": words})
    return doc


def update(link: dict[str, Any], new: dict[str, Any], user: dict[str, Any]) -> None:
    change = dict(new)
    if "title" in change and not change["title"].strip():
        raise BadInput("标题不能为空，读者看到的就是它")
    if "title" in change:
        change["title"] = change["title"].strip()
    if "keywords" in change:
        change["keywords"] = _words(change["keywords"])
    if not change:
        raise BadInput("没有要改的内容")
    col(POOL).update_one({"_id": link["link_id"]}, {"$set": change})
    audit("link_updated", actor=user, target=link["link_id"], detail=change)


def remove(link: dict[str, Any], user: dict[str, Any]) -> None:
    soft_delete(POOL, {"link_id": link["link_id"]}, actor=user, action="link_deleted", target=link["link_id"], detail={"url": link["url"]})


def check(link: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    found = look(link["url"])
    col(POOL).update_one({"_id": link["link_id"]}, {"$set": found})
    audit("link_checked", actor=user, target=link["link_id"], detail={"state": found["state"], "why": found["why"]})
    return found


def collect(product_id: str, user: dict[str, Any]) -> int:
    """把我们发在官网的文章，和最近一次检查看到的官网页面收进来。人删掉的不再收。返回新加了几条。"""
    ours = set(config(product_id)["domains"])
    rows = [(r.get("published_url") or "", (r.get("content") or {}).get("title") or "")
            for r in col("publish_records").find(standing({"product_id": product_id})).sort("published_at", -1)]
    if last := col("site_checks").find_one(live({"product_id": product_id}), sort=[("at", -1)]):
        rows += [(p["url"], p["title"]) for p in last["pages"] if not p["error"] and not p["noindex"]]
    room, added = MAX_LINKS - col(POOL).count_documents(live({"product_id": product_id})), 0
    for url, title in rows:
        if added >= room:
            break
        if not title or not is_web(url) or main_site(url) not in ours or col(POOL).find_one({"_id": _id(product_id, url)}):
            continue
        try:
            _insert(product_id, url, title, {"created_by": user["username"]})
            added += 1
        except DuplicateKeyError:
            pass  # 别人同时点了收集
    audit("links_collected", actor=user, target=product_id, detail={"added": added})
    return added


def check_one() -> bool:
    """执行进程闲着的时候查一条超过一天没查的，返回有没有查。先占住再查，几个进程不会查同一条。"""
    link = col(POOL).find_one(live({"enabled": True, "$or": [{"checked_at": None}, {"checked_at": {"$lt": _now() - AGAIN}}]}), sort=[("checked_at", 1)])
    if not link or not col(POOL).update_one({"_id": link["_id"], "checked_at": link["checked_at"]}, {"$set": {"checked_at": _now()}}).modified_count:
        return False
    col(POOL).update_one({"_id": link["_id"]}, {"$set": look(link["url"])})
    return True


_SHOWN = ("link_id", "url", "title", "keywords", "enabled", "state", "why", "checked_at")


def board(product_id: str) -> list[dict[str, Any]]:
    return [{k: x.get(k) for k in _SHOWN} for x in col(POOL).find(live({"product_id": product_id})).sort("created_at", -1)]


def _usable(product_id: str, **only: Any) -> list[dict[str, Any]]:
    return list(col(POOL).find(live({"product_id": product_id, "enabled": True, "state": {"$ne": "dead"}, **only})).sort("created_at", -1))


def suggest(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """能附在这篇后面的，关键词对得上的排前面，写在标题和问题里的更靠前。不含这篇自己。"""
    head = f"{draft.get('title') or ''}\n{draft.get('question_text') or ''}".lower()
    body = "\n".join([draft.get("summary") or "", *(draft.get("body_paragraphs") or [])]).lower()
    own = {_id(draft["product_id"], r.get("published_url") or "") for r in col("publish_records").find(live({"draft_id": draft["draft_id"]}))}
    rows = []
    for x in _usable(draft["product_id"]):
        hits = [w for w in x["keywords"] if w.lower() in head or w.lower() in body]
        if x["link_id"] not in own:
            rows.append((sum(3 if w.lower() in head else 1 for w in hits), {**{k: x[k] for k in ("link_id", "url", "title", "state")}, "hits": hits}))
    forms = [{"link_id": f["form_id"], "url": leads.address(f, draft["draft_id"]), "title": f["title"], "state": "ok", "hits": ["留言表"]} for f in leads.as_links(draft["product_id"])]
    return forms + [x for _, x in sorted(rows, key=lambda r: -r[0])]


def chosen(product_id: str, link_ids: list[str], draft_id: str = "") -> list[dict[str, str]]:
    """人选好的几条，按选的顺序。有一条不能用就不建任务。留言表的网址里带上稿子编号，好知道留言是哪篇带来的。"""
    ids = list(dict.fromkeys(link_ids))
    found = {x["link_id"]: x for x in _usable(product_id, link_id={"$in": ids})} if ids else {}
    if any(i.startswith(leads.ID) for i in ids):
        found |= {f["form_id"]: {"link_id": f["form_id"], "url": leads.address(f, draft_id), "title": f["title"]} for f in leads.as_links(product_id) if f["form_id"] in ids}
    if len(found) < len(ids):
        raise PublishError("选的链接里有删掉、停用或打不开的，刷新后重新选")
    return [{k: found[i][k] for k in ("link_id", "url", "title")} for i in ids]


def still_good(links: list[dict[str, str]]) -> list[dict[str, str]]:
    """发之前再看一眼：排队期间打不开了、删了、停用了的去掉。"""
    if not links:
        return []
    ok = {x["link_id"] for x in col(POOL).find(live({"link_id": {"$in": [x["link_id"] for x in links]}, "enabled": True, "state": {"$ne": "dead"}}))}
    ok |= {f["form_id"] for f in col("lead_forms").find(live({"form_id": {"$in": [x["link_id"] for x in links]}, "on": True}))}
    return [x for x in links if x["link_id"] in ok]
