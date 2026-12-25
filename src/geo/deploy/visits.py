"""从网站的访问日志里数两样：哪些爬虫来过，我们发的文章和里面的链接有多少人点。docs/31 §6.2。

日志里有访客的 IP 和网址参数，都不留，只存次数。爬虫的名字是访客自己报的，可能有假。
点击不用改链接：访客从哪一页点过来的，浏览器会报给网站，日志里一般都记着。
"""
from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from typing import Any, Iterable
from urllib.parse import unquote, urlsplit

from ..db import col
from ..publish.records import registered
from ..report.sources import main_site
from ..utils.soft_delete import audit, live
from .check import BOTS

_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_DAY = re.compile(r"(\d{2})/([A-Z][a-z]{2})/(\d{4})|(20\d{2})-(\d{2})-(\d{2})")
_PATH = re.compile(r"\b(?:GET|HEAD)\s+(?:https?://[^/\s]+)?(/[^\s\"?]*)[^\s\"]*")
_CAME = re.compile(r"https?://[^\s\"]+")
_BOT = re.compile("|".join(map(re.escape, BOTS)), re.I)
_NAME = {b.lower(): b for b in BOTS}
LINE_MAX, PATHS = 4000, 5


def _day(line: str) -> str | None:
    if not (m := _DAY.search(line)):
        return None
    try:
        return date(int(m[3]), _MONTHS[m[2]], int(m[1])).isoformat() if m[1] else date(int(m[4]), int(m[5]), int(m[6])).isoformat()
    except (KeyError, ValueError):
        return None


def _path(path: str) -> str:
    return unquote(path).rstrip("/")


def _articles(product_id: str) -> list[dict[str, Any]]:
    """带着链接的文章和专题，新的在前：[{title, url, links: [{title, url}]}]。"""
    out, seen = [], set()
    for r in col("publish_records").find(registered({"product_id": product_id})).sort([("published_at", -1), ("record_id", 1)]):
        url, content = r.get("published_url") or "", r.get("content") or {}
        links = [*(content.get("items") or []), *(r.get("links") or [])]
        if links and main_site(url) and url not in seen:
            seen.add(url)
            out.append({"title": content.get("title") or url, "url": url, "links": [{"title": x["title"], "url": x["url"]} for x in links]})
    return out


def _clicks(articles: list[dict[str, Any]], views: Counter, moves: Counter, came: bool) -> list[dict[str, Any]]:
    """n 是 None 表示这份日志看不出来：没记访客从哪来，或者链接在别的网站上。"""
    out = []
    for a in articles:
        here, start = main_site(a["url"]), _path(urlsplit(a["url"]).path)
        out.append({"title": a["title"], "url": a["url"], "n": views[start], "links": [
            {**x, "n": moves[(here, start, _path(urlsplit(x["url"]).path))] if came and main_site(x["url"]) == here else None} for x in a["links"]]})
    return out


def count(lines: Iterable[str], articles: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    n = Counter()
    paths: dict[str, Counter] = defaultdict(Counter)
    days, total = set(), 0
    starts = {(main_site(a["url"]), _path(urlsplit(a["url"]).path)) for a in articles or []}
    views, moves, came = Counter(), Counter(), False
    for line in lines:
        line = line[:LINE_MAX]
        if not (path := _PATH.search(line)):
            continue
        total += 1
        if day := _day(line):
            days.add(day)
        if m := _BOT.search(line, path.end()):  # 名字在网址后面；网址里带着爬虫名的不算
            bot = _NAME[m[0].lower()]
            n[bot] += 1
            paths[bot][path[1][:200]] += 1
        elif articles:
            views[to := _path(path[1])] += 1
            if m := _CAME.search(line, path.end()):
                came = True
                if (host := main_site(m[0])) and (start := (host, _path(urlsplit(m[0]).path))) in starts:  # 先看 host：来源是访客报的，可能不是正经网址
                    moves[(*start, to)] += 1
    return {"lines": total, "first": min(days, default=None), "last": max(days, default=None),
            "bots": [{"bot": b, "owner": BOTS[b], "n": k, "paths": [{"path": p, "n": c} for p, c in paths[b].most_common(PATHS)]} for b, k in n.most_common()],
            "absent": [f"{b}（{who}）" for b, who in BOTS.items() if not n[b]],
            "articles": _clicks(articles or [], views, moves, came), "came_from": came}


def save(product_id: str, lines: Iterable[str], user: dict[str, Any]) -> dict[str, Any]:
    found = count(lines, _articles(product_id))
    if not found["lines"]:
        raise ValueError("这个文件里没有读出访问记录。要网站服务器的访问日志（access log），文字格式，压缩过的先解开")
    doc = {"visit_id": f"sv-{uuid.uuid4().hex[:8]}", "product_id": product_id, "at": datetime.now(timezone.utc), "by": user.get("username"), **found}
    col("site_visits").insert_one(dict(doc))
    audit("site_visits_imported", actor=user, target=product_id, detail={"lines": found["lines"], "bots": len(found["bots"])})
    return view(doc)


def view(d: dict[str, Any]) -> dict[str, Any]:
    return {**{k: d[k] for k in ("by", "lines", "first", "last", "bots", "absent")}, "articles": d.get("articles") or [], "came_from": d.get("came_from", False), "at": str(d["at"])}


def latest(product_id: str) -> dict[str, Any] | None:
    d = col("site_visits").find_one(live({"product_id": product_id}), sort=[("at", -1)])
    return view(d) if d else None
