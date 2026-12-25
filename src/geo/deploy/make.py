"""给官网生成站点地图、结构化数据和 llms.txt，由网站的技术同事放上去。docs/31 §6.5。

只写三样东西：查官网时看到的网址、我们发在官网上的文章、确认过的品牌资料。不用模型，不改网站。价格常变，不写进去。
"""
from __future__ import annotations

import json
from datetime import timezone
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from ..db import col
from ..facts.store import usable_facts
from ..publish.records import registered
from ..report.rivals import config
from ..scoring.claims import BEIJING
from ..utils.jsonld import article_ld
from ..utils.product_match import brand_config, product_name
from ..utils.soft_delete import live
from .check import FILES, MAX_URLS, _host

MAX_FACTS = 50


class NotReady(RuntimeError):
    """还不能生成，说明写给操作的人看。"""


def _articles(product_id: str, domain: str) -> list[dict[str, Any]]:
    """我们发在这个官网上的文章，同一个网址只留最近的一次。"""
    found: dict[str, dict[str, Any]] = {}
    for r in col("publish_records").find(registered({"product_id": product_id})).sort("published_at", 1):
        url, content = r.get("published_url") or "", r.get("content") or {}
        if _host(url) == domain:
            at = r["published_at"]
            day = at.replace(tzinfo=at.tzinfo or timezone.utc).astimezone(BEIJING).date().isoformat()
            found.pop(url, None)
            found[url] = {"url": url, "title": content.get("title") or "", "summary": content.get("summary") or "", "day": day}
    return list(found.values())


# ---- 站点地图 ----

def _site_map(doc: dict[str, Any], articles: list[dict[str, Any]]) -> dict[str, Any] | None:
    found = doc["found"]
    bad = {p["url"].rstrip("/") for p in doc["pages"] if p["error"] or p["noindex"]}
    days = {a["url"].rstrip("/"): a["day"] for a in articles}
    urls, seen = [], {u.rstrip("/") for u in found["map"]} | bad
    for u in [doc["pages"][0]["url"], *found["links"], *(a["url"] for a in articles)]:
        if u.rstrip("/") not in seen and not FILES.search(urlsplit(u).path):
            seen.add(u.rstrip("/"))
            urls.append(u)
    if not urls:
        return None
    cut = found["cut"] or len(urls) > MAX_URLS
    urls = urls[:MAX_URLS]
    rows = "".join(f"  <url><loc>{escape(u)}</loc>{f'<lastmod>{d}</lastmod>' if (d := days.get(u.rstrip('/'))) else ''}</url>\n" for u in urls)
    name = "sitemap-geo.xml" if found["map"] else "sitemap.xml"
    home = urlsplit(doc["pages"][0]["url"])
    how = (f"官网已经有网站地图了，这一份只写了里面没有的 {len(urls)} 个网址。" if found["map"] else "")
    how += f"放到网站根目录，再在 robots.txt 里加一行：Sitemap: {home.scheme}://{home.netloc}/{name}。网址来自官网上看到的链接，没有逐个打开，请技术同事过一遍"
    if cut:
        how += f"。网站的网址太多，这份不全，最多写 {MAX_URLS} 个，建议用建站系统自带的网站地图"
    return {"name": name, "label": "站点地图", "count": len(urls), "how": how,
            "text": f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{rows}</urlset>\n'}


# ---- 结构化数据 ----

def _products(facts: list[dict[str, Any]], brand: str, names: list[str]) -> list[dict[str, Any]]:
    """每个产品写得清楚的参数。带条件的、说「不是」的、没读懂的、等人重看的都不写，免得写错。主体填的是品牌名的，看不出是哪个产品，也不写。"""
    found: dict[str, dict[tuple[str, str], None]] = {}
    for f in facts:
        name = f["entity"]
        if name in (brand, *names):
            continue
        for t in [] if f.get("triples_stale") else f.get("triples") or []:
            if t["subject"].startswith(name) and t["attribute"] != "描述" and t["polarity"] == "+" and not t["scope"] and not t["rest"]:
                part = t["subject"][len(name):]  # 「咖啡机水箱」的容量，写成「水箱容量」
                found.setdefault(name, {})[(f"{part}{t['attribute']}", f"{t['value']}{t['unit']}")] = None
    return [{"@context": "https://schema.org", "@type": "Product", "name": name, "brand": {"@type": "Brand", "name": brand},
             "additionalProperty": [{"@type": "PropertyValue", "name": k, "value": v} for k, v in rows]} for name, rows in found.items()]


def _script(data: dict[str, Any]) -> str:
    text = json.dumps(data, ensure_ascii=False, indent=2).replace("<", "\\u003c")  # 内容里有 </script> 也不会提前结束
    return f'<script type="application/ld+json">\n{text}\n</script>'


def _structured(doc: dict[str, Any], names: list[str], brand: str, facts: list[dict[str, Any]], articles: list[dict[str, Any]]) -> dict[str, Any]:
    home = doc["pages"][0]
    org_id = f"{home['url'].rstrip('/')}/#organization"
    org = {"@context": "https://schema.org", "@type": "Organization", "@id": org_id, "name": brand, "url": home["url"],
           **({"alternateName": more} if (more := [n for n in names if n != brand]) else {}),
           **({"description": home["summary"]} if home.get("summary") else {})}
    site = {"@context": "https://schema.org", "@type": "WebSite", "name": brand, "url": home["url"], "inLanguage": "zh-CN", "publisher": {"@id": org_id}}
    parts = [("首页", org), ("首页", site), *((f"讲「{p['name']}」的产品页", p) for p in _products(facts, brand, names)),
             *((a["url"], article_ld(a, brand, a["day"], a["url"])) for a in articles)]
    text = "\n\n".join(f"<!-- 放在：{where.replace('--', '- -').replace('>', '')} -->\n{_script(data)}" for where, data in parts)
    return {"name": "structured-data.html", "label": "结构化数据", "count": len(parts), "text": text + "\n",
            "how": "一段一段放到注释里写的那一页，贴在 <head> 里，不要整份放在一页。页面上要看得到同样的内容，看不到的那一项就删掉。"
                   "建站系统已经自动加了的不用重复加。它帮搜索引擎认内容，对 AI 引用有没有用，还没有定论"}


# ---- llms.txt ----

def _line(text: str) -> str:
    return " ".join(text.replace("[", "(").replace("]", ")").split())


def _llms(doc: dict[str, Any], brand: str, facts: list[dict[str, Any]], articles: list[dict[str, Any]]) -> dict[str, Any]:
    home, *rest = doc["pages"]
    ours = {a["url"].rstrip("/") for a in articles}
    pages = [p for p in rest if not p["error"] and not p["noindex"] and p["title"] and p["url"].rstrip("/") not in ours]

    def links(rows: list[dict[str, Any]]) -> list[str]:
        return [f"- [{_line(r['title'])}]({r['url']})" + (f": {_line(r['summary'])}" if r.get("summary") else "") for r in rows]
    out = [f"# {_line(brand)}", ""]
    if home.get("summary"):
        out += [f"> {_line(home['summary'])}", ""]
    for title, rows in (("品牌资料", [f"- {_line(f['fact'])}" for f in facts[:MAX_FACTS]]), ("主要页面", links([{**home, "title": home["title"] or "首页"}, *pages])), ("文章", links(articles))):
        if rows:
            out += [f"## {title}", "", *rows, ""]
    return {"name": "llms.txt", "label": "llms.txt", "count": None, "text": "\n".join(out).rstrip() + "\n",
            "how": "放到网站根目录。这是写给 AI 看的网站说明，没有查到哪家国内的 AI 说过会读它，有空再放"}


def files(product_id: str, domain: str) -> list[dict[str, Any]]:
    if domain not in config(product_id)["domains"]:
        raise ValueError("只能给「品牌资料 › 品牌」里填过的官网生成")
    doc = col("site_checks").find_one(live({"product_id": product_id, "domain": domain}), sort=[("at", -1)])
    if not doc or "found" not in doc:  # 1.3 以前查的没有记网址
        raise NotReady("先查一遍官网，再来生成")
    if doc["pages"][0]["error"]:
        raise NotReady("上次查的时候首页打不开，先处理好，再查一遍")
    names, _ = brand_config(product_id)
    brand, articles = product_name(product_id), _articles(product_id, domain)
    facts = [f for f in usable_facts(product_id) if f.get("fact_type") != "price" and not any("价" in t["attribute"] for t in f.get("triples") or [])]
    made = [_site_map(doc, articles), _structured(doc, names, brand, facts, articles), _llms(doc, brand, facts, articles)]
    return [f for f in made if f]
