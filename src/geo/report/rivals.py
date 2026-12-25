"""竞品：名单由人定，直接在回答原文里找名字，不用模型，也不影响打分。docs/31 §2.2。

打分时只有提到我们的回答才会抽品牌名单，没提到我们的那些回答里写了谁，只有这里看得到。
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Callable

from ..collector.platforms import PLATFORMS, platform_label
from ..db import col
from ..publish.sites import clean_domain
from ..utils.product_match import brand_config, find_mentions, product_name
from ..utils.snapshots import is_core
from ..utils.soft_delete import audit, live
from .metrics import rounds_to_read, rows_of
from .sources import main_site, page_key

MAX_RIVALS = 20


def config(product_id: str) -> dict[str, Any]:
    """{domains: 我们的官网, rivals: [{name, aliases, domains}]}"""
    p = col("products").find_one(live({"product_id": product_id})) or {}
    return {"domains": p.get("domains") or [], "rivals": p.get("rivals") or []}


def save(product_id: str, domains: list[str], rivals: list[dict[str, Any]], user: dict[str, Any]) -> dict[str, Any]:
    """写错的当场报出来：和我们重名、两家重名、同一个域名写在两家。"""
    def words(items: list[str]) -> list[str]:
        return list(dict.fromkeys(w for x in items if (w := x.strip())))

    mine, _ = brand_config(product_id)
    taken = {w.lower(): "我们自己" for w in mine}
    new = {"domains": list(dict.fromkeys(clean_domain(d) for d in words(domains))), "rivals": []}
    hosts = {d: "我们自己" for d in new["domains"]}
    if len(rivals) > MAX_RIVALS:
        raise ValueError(f"最多填 {MAX_RIVALS} 家")
    for r in rivals:
        name = r["name"].strip()
        if not name:
            raise ValueError("竞品名称不能空")
        names = words([name, *r.get("aliases", [])])
        for w in names:
            if len(w) < 2:
                raise ValueError(f"「{w}」只有一个字，会找错")
            if (owner := taken.get(w.lower())) and owner != name:
                raise ValueError(f"「{w}」已经写在「{owner}」名下")
            taken[w.lower()] = name
        its = list(dict.fromkeys(clean_domain(d) for d in words(r.get("domains", []))))
        for d in its:
            if (owner := hosts.get(d)) and owner != name:
                raise ValueError(f"域名 {d} 已经写在「{owner}」名下")
            hosts[d] = name
        if any(x["name"] == name for x in new["rivals"]):
            raise ValueError(f"「{name}」写了两次")
        new["rivals"].append({"name": name, "aliases": names[1:], "domains": its})
    old = config(product_id)
    if old != new:
        col("products").update_one({"product_id": product_id}, {"$set": new})
    audit("rivals_saved", actor=user, target=product_id, detail={"from": old, "to": new})
    return new


def names_in(text: str, rivals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """回答里写到的竞品 [{name, start, end}]，按出现的先后。"""
    found = [{"name": r["name"], "start": m["start"], "end": m["start"] + len(m["text"])}
             for r in rivals for m in find_mentions(text, [r["name"], *r["aliases"]])]
    return sorted(found, key=lambda m: m["start"])


def owner_finder(product_id: str) -> Callable[[str], dict[str, str] | None]:
    """网址 -> 是谁的：我们的官网、我们发出去的文章、哪家竞品的官网。都不是返回 None。"""
    conf = config(product_id)
    owner = {d: {"kind": "own", "name": "我们的官网"} for d in conf["domains"]}
    owner |= {d: {"kind": "rival", "name": r["name"]} for r in conf["rivals"] for d in r["domains"]}
    ours = {key for r in col("publish_records").find(live({"product_id": product_id}), {"published_url": 1})
            if (key := page_key(r.get("published_url") or ""))}

    def find(url: str) -> dict[str, str] | None:
        if page_key(url) in ours:
            return {"kind": "article", "name": "我们发的文章"}
        parts = (main_site(url) or "").split(".")
        return next((owner[d] for i in range(len(parts)) if (d := ".".join(parts[i:])) in owner), None)
    return find


def overview(version: str, product_id: str) -> dict[str, Any]:
    """只算不含品牌名的自然原题。各家的合计看最近采完的一轮；按题看时，这一轮没问到的题用它最近一次问的。brands 第一个是我们自己。"""
    conf = config(product_id)
    words, exclude = brand_config(product_id)
    known = {w.lower() for w in words} | {w.lower() for r in conf["rivals"] for w in [r["name"], *r["aliases"]]}
    platforms, seen = [], Counter()
    cells: dict[str, dict[str, Any]] = {}
    for p in PLATFORMS:
        back = rounds_to_read(version, p, product_id)
        if not back:
            continue
        rows: list[dict[str, Any]] = []
        old: list[dict[str, Any]] = []  # 最近一轮没问到的题
        for i, no in enumerate(back):
            have = {r["snapshot"]["question_id"] for r in rows + old}
            (old if i else rows).extend(r for r in rows_of(version, p, no, product_id) if is_core(r["question"]) and r["snapshot"]["question_id"] not in have)
        hits, first = Counter(), Counter()
        for i, r in enumerate(rows + old):
            text = r["snapshot"]["raw_answer_full"]
            spots = [{"name": "", "start": m["start"]} for m in find_mentions(text, words, exclude)] + names_in(text, conf["rivals"])
            names = {s["name"] for s in spots}
            if i < len(rows):
                hits.update(names)
            if spots and i < len(rows):
                first[min(spots, key=lambda s: s["start"])["name"]] += 1
            seen.update({b for b in ((r["score"] or {}).get("dimensions", {}).get("rank_pr") or {}).get("order") or []
                         if b.lower() not in known})
            q = cells.setdefault(r["snapshot"]["question_id"], {"text": (r["question"] or {}).get("text") or "", "asked": 0, "hits": Counter()})
            q["asked"] += 1
            q["hits"].update(names)
        platforms.append({"platform": p, "label": platform_label(p), "round": back[0], "asked": len(rows), "hits": dict(hits), "first": dict(first)})
    best = lambda q: max((n for name, n in q["hits"].items() if name), default=0)  # noqa: E731
    questions = sorted(({"question_id": qid, **q, "hits": dict(q["hits"])} for qid, q in cells.items()),
                       key=lambda q: (q["hits"].get("", 0) - best(q), q["text"]))
    return {**conf, "brand": product_name(product_id), "platforms": platforms, "questions": questions,
            "suggestions": [{"name": n, "times": t} for n, t in seen.most_common(12)]}
