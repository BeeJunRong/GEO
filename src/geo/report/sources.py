"""引用来源统计：哪些网站被引用，哪些反复出现（常驻来源）。纯计算，不连数据库。

同一个问题每次搜到的网页变化很大，多次都出现的来源才说明问题（ChatGPT 引用机制，WSDM 2027）。
"""
from __future__ import annotations

from collections import Counter
from typing import Any
from urllib.parse import urlsplit

PLATFORM_HOSTS = ("doubao.com",)  # 平台自己的页面链接，不算引用来源
MIN_ASKED = 3  # 少于 3 次看不出是否反复出现，不判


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
    """通道不返回来源时，采集会记 unavailable；这样的回答不能当成「没有引用」。"""
    return row["snapshot"].get("cited_urls_status") != "unavailable"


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
