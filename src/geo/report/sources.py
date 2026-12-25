"""引用来源统计：哪些网站被引用，哪些反复出现（常驻来源），每个问题引用了哪几个网页。纯计算，不连数据库。

同一个问题每次搜到的网页变化很大，多次都出现的来源才说明问题（ChatGPT 引用机制，WSDM 2027）。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Callable
from urllib.parse import quote, urlsplit

PLATFORM_HOSTS = ("doubao.com",)  # 平台自己的页面链接，不算引用来源
MIN_ASKED = 3  # 少于 3 次看不出是否反复出现，不判
MOBILE = ("m.", "wap.")  # 手机版域名的开头。mobile. 不算：有的网站拿它放手机频道
TRACKING = {"spm", "spm_id_from", "vd_source", "gclid", "fbclid", "msclkid", "bd_vid"}  # 另有 utm_ 开头的。拿不准的不列
ANCHOR = re.compile(r"[\w\-.:%]*")  # 普通锚点。带 / = ! 的可能是页面路由


def site(url: str) -> str | None:
    """引用链接归到网站；平台自己的链接和无法解析的链接返回 None。"""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    host = host.removeprefix("www.")
    if not host or any(host == h or host.endswith("." + h) for h in PLATFORM_HOSTS):
        return None
    return host


def _hosts(row: dict[str, Any]) -> set[str]:
    return {h for h in map(site, row["snapshot"].get("cited_urls") or []) if h}


def has_source_info(row: dict[str, Any]) -> bool:
    """这条回答拿没拿到来源信息；没拿到的不能当成「没有引用」。docs/05 §9。

    早期的网页快照没记状态，一个来源链接都没有时，分不清是没引用还是没抓到，不算。
    """
    status = row["snapshot"].get("cited_urls_status")
    return status == "ok" if status else bool(_hosts(row))


def count_sites(rows: list[dict[str, Any]]) -> tuple[Counter, int]:
    """(网站 -> 引用它的回答数, 带引用的回答数)。同一回答引用同一网站多个页面只算一次。"""
    count: Counter = Counter()
    with_links = 0
    for r in rows:
        hosts = _hosts(r)
        with_links += bool(hosts)
        count.update(hosts)
    return count, with_links


def resident_sites(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个问题的常驻来源：八成以上（向上取整）回答都引用的网站，问 5 次时是至少 4 次。

    asked 只数有来源信息的回答；不到 3 次时 judged 为 False，不判。
    """
    by_q: dict[Any, list[dict[str, Any]]] = {}
    for r in filter(has_source_info, rows):
        by_q.setdefault(r["snapshot"].get("question_id"), []).append(r)
    out = []
    for qid, group in by_q.items():
        asked = len(group)
        need = -(-asked * 4 // 5)
        judged = asked >= MIN_ASKED
        found = [(h, n) for h, n in count_sites(group)[0].items() if n >= need] if judged else []
        out.append({"question_id": qid, "question": (group[0]["question"] or {}).get("text") or str(qid),
                    "asked": asked, "judged": judged, "sites": sorted(found, key=lambda x: (-x[1], x[0]))})
    return out


# ---- 去哪发：按 问题 × 平台 列出网站和网页（docs/05 §13） ----
def main_site(url: str) -> str | None:
    """同 site()，另把手机版域名归到主域名。"""
    host = site(url)
    rest = next((host[len(m):] for m in MOBILE if host and host.startswith(m)), "")
    return rest if "." in rest else host


def _tracking(param: str) -> bool:
    name = param.split("=")[0].lower()
    return name in TRACKING or name.startswith("utm_")


def _percent(text: str) -> str:
    """中文统一写成 %E9%99%A4 这样，大小写也统一。% 写法不解开：%2F 和 / 不是一回事。"""
    text = "".join(c if c.isascii() else quote(c, errors="replace") for c in text)
    return re.sub(r"%[0-9a-fA-F]{2}", lambda m: m[0].upper(), text)


def page_key(url: str) -> tuple[str, ...] | None:
    """两个网址的这个值一样，就当成同一个网页；不算来源的返回 None。拿不准的差别都留着，不合并。"""
    if not (host := site(url)):
        return None
    u = urlsplit(url)
    path = u.path.rstrip("/")
    port = re.search(r"(?::([^:\]]*))?$", u.netloc.rpartition("@")[2])[1] or ""
    anchor = u.fragment.partition(":~:")[0]
    return ("" if u.scheme in ("http", "https") else u.scheme,
            main_site(url) if path else host,  # 手机版首页的内容常常不一样，不合并
            "" if port == {"http": "80", "https": "443"}.get(u.scheme) else port,
            _percent(path), _percent("&".join(p for p in u.query.split("&") if p and not _tracking(p))),
            "" if ANCHOR.fullmatch(anchor) else _percent(anchor))


def _cited(rows: list[dict[str, Any]], site_of: Callable[[str], str | None]) -> dict[str, Any]:
    known = [r for r in rows if has_source_info(r)]
    sites: Counter = Counter()
    pages: Counter = Counter()
    where: dict[tuple, str] = {}  # 网页 -> 网站
    written: dict[tuple, Counter] = defaultdict(Counter)  # 网页 -> 回答里的各种写法
    for r in known:
        found = {u: key for u in set(r["snapshot"].get("cited_urls") or []) if (key := page_key(u))}
        for url, key in found.items():
            where[key] = site_of(url)
            written[key][url] += 1
        pages.update(set(found.values()))
        sites.update({where[key] for key in found.values()})
    listed: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for key, n in pages.items():
        url = min(written[key], key=lambda u: (-written[key][u], not u.startswith("https:"), len(u), u))
        listed[where[key]].append({"url": url, "times": n})
    return {"asked": len(rows), "known": len(known), "sites": [
        {"site": s, "times": n, "pages": sorted(listed[s], key=lambda p: (-p["times"], p["url"]))}
        for s, n in sorted(sites.items(), key=lambda x: (-x[1], x[0]))]}


def cited_by_question(rows: list[dict[str, Any]],
                      site_of: Callable[[str], str | None] = main_site) -> dict[tuple, dict[str, Any]]:
    """每个问题在每个平台上，引用过哪些网站、哪几个网页。返回 {(问题编号, 平台): 结果}。

    asked 是回答数，known 是其中有来源信息的；times 是有几条回答引用过，不是链接数。
    site_of 把网址归到网站，默认一个域名一个网站；登记过的网站由 publish/sites.py 的 finder 来归。
    """
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[r["snapshot"].get("question_id"), r["snapshot"].get("platform")].append(r)
    return {k: _cited(g, site_of) for k, g in groups.items()}


def source_change(base: list[dict[str, Any]], cur: list[dict[str, Any]]) -> dict[str, Any]:
    """两轮引用的网站有什么变化：added 新增、gone 消失、kept 持续出现、unsure 说不准。传进来的两轮要是同一平台、同一批没改过的题。

    只有另一轮这道题的每条回答都拿到了来源信息，才能说「没有了」或「新出现」；缺一条就算说不准。
    base、cur 是引用了它的回答编号，点开能看原文。
    """
    def by_question(rows: list[dict[str, Any]]) -> dict[Any, dict[str, Any]]:
        out: dict[Any, dict[str, Any]] = {}
        for r in rows:
            one = out.setdefault(r["snapshot"]["question_id"], {"asked": 0, "known": 0, "sites": defaultdict(list), "text": (r["question"] or {}).get("text") or ""})
            one["asked"] += 1
            if has_source_info(r):
                one["known"] += 1
                for host in {h for u in r["snapshot"].get("cited_urls") or [] if (h := main_site(u))}:
                    one["sites"][host].append(str(r["snapshot"]["_id"]))
        return out
    was, now = by_question(base), by_question(cur)
    states: dict[str, set[str]] = defaultdict(set)
    ids: dict[str, dict[str, list[str]]] = defaultdict(lambda: {"base": [], "cur": []})
    for qid in was.keys() & now.keys():
        a, b = was[qid], now[qid]
        for host in a["sites"].keys() | b["sites"].keys():
            ids[host]["base"] += a["sites"].get(host, [])
            ids[host]["cur"] += b["sites"].get(host, [])
            other = b if host in a["sites"] else a
            sure = other["known"] == other["asked"]
            states[host].add("kept" if host in a["sites"] and host in b["sites"] else ("gone" if other is b else "added") if sure else "unsure")
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in ("added", "gone", "kept", "unsure")}
    for host, seen in ids.items():
        kind = "kept" if seen["base"] and seen["cur"] else "unsure" if "unsure" in states[host] else next(iter(states[host]))
        out[kind].append({"site": host, **seen})
    for rows in out.values():
        rows.sort(key=lambda s: (-len(s["base"]) - len(s["cur"]), s["site"]))
    count = lambda side: {k: sum(q[k] for q in side.values()) for k in ("asked", "known")}  # noqa: E731
    return {**out, "base": count(was), "cur": count(now)}
