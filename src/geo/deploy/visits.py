"""哪些爬虫来过官网：从网站的访问日志里数。docs/31 §6.2。

日志里有访客的 IP 和网址参数，都不留：只存每家爬虫来了几次、看了哪几页。名字是访客自己报的，可能有假。
"""
from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from typing import Any, Iterable

from ..db import col
from ..utils.soft_delete import audit, live
from .check import BOTS

_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_DAY = re.compile(r"(\d{2})/([A-Z][a-z]{2})/(\d{4})|(20\d{2})-(\d{2})-(\d{2})")
_PATH = re.compile(r"\b(?:GET|HEAD)\s+(?:https?://[^/\s]+)?(/[^\s\"?]*)[^\s\"]*")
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


def count(lines: Iterable[str]) -> dict[str, Any]:
    n = Counter()
    paths: dict[str, Counter] = defaultdict(Counter)
    days, total = set(), 0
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
    return {"lines": total, "first": min(days, default=None), "last": max(days, default=None),
            "bots": [{"bot": b, "owner": BOTS[b], "n": k, "paths": [{"path": p, "n": c} for p, c in paths[b].most_common(PATHS)]} for b, k in n.most_common()],
            "absent": [f"{b}（{who}）" for b, who in BOTS.items() if not n[b]]}


def save(product_id: str, lines: Iterable[str], user: dict[str, Any]) -> dict[str, Any]:
    found = count(lines)
    if not found["lines"]:
        raise ValueError("这个文件里没有读出访问记录。要网站服务器的访问日志（access log），文字格式，压缩过的先解开")
    doc = {"visit_id": f"sv-{uuid.uuid4().hex[:8]}", "product_id": product_id, "at": datetime.now(timezone.utc), "by": user.get("username"), **found}
    col("site_visits").insert_one(dict(doc))
    audit("site_visits_imported", actor=user, target=product_id, detail={"lines": found["lines"], "bots": len(found["bots"])})
    return view(doc)


def view(d: dict[str, Any]) -> dict[str, Any]:
    return {**{k: d[k] for k in ("by", "lines", "first", "last", "bots", "absent")}, "at": str(d["at"])}


def latest(product_id: str) -> dict[str, Any] | None:
    d = col("site_visits").find_one(live({"product_id": product_id}), sort=[("at", -1)])
    return view(d) if d else None
