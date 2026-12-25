"""官网检查：AI 和搜索引擎的爬虫能不能进来、进来以后读不读得到、写的和品牌资料对不对得上。docs/31 §6.1。

只用程序规则，不用模型。只看服务器给出来的网页，不运行脚本：多数爬虫也不运行。只连公网地址（diagnosis/fetch.py）。
"""
from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlsplit

import lxml.html
from lxml import etree

from ..content.outside import wrong_claims
from ..db import col
from ..diagnosis import fetch
from ..diagnosis.page import _decode, parse_page
from ..report.rivals import config
from ..utils.product_match import brand_config, find_mentions
from ..utils.soft_delete import audit, live

# 爬虫在访问时报的名字 -> 是谁家的。只列公开说过自己名字的；DeepSeek、Kimi 等没有核对到公开的名字，不列
BOTS = {"Bytespider": "字节跳动", "Baiduspider": "百度", "Sogou web spider": "搜狗", "360Spider": "360", "YisouSpider": "神马", "PetalBot": "花瓣搜索",
        "bingbot": "必应", "Googlebot": "谷歌", "GPTBot": "OpenAI", "OAI-SearchBot": "OpenAI", "ClaudeBot": "Anthropic", "PerplexityBot": "Perplexity"}
HOME_BOTS = ("Bytespider", "Baiduspider", "Sogou web spider", "360Spider", "YisouSpider", "bingbot")  # 挡了这几家，国内的搜索和 AI 多半读不到
MAX_PAGES = 10
MAX_URLS = 2000          # 记下来做站点地图的网址，最多这么多
FILES = re.compile(r"\.(jpe?g|png|gif|webp|svg|pdf|zip|rar|mp4|docx?|xlsx?|xml)$", re.I)
MIN_CHARS = 200          # 正文少于这么多字，算读不到东西
SENTENCES = 400          # 最多核对多少句，免得一次查太久
AGAIN_AFTER = timedelta(seconds=30)
XML = ("application/xml", "text/xml")


class TooSoon(RuntimeError):
    """刚查过，或者还在查。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- robots.txt ----
def rules_of(text: str) -> tuple[list[tuple[set[str], list[tuple[bool, str]]]], list[str]]:
    """([(爬虫名, [(许不许, 路径)])], 写在里面的网站地图)"""
    groups: list[tuple[set[str], list[tuple[bool, str]]]] = []
    maps, naming = [], False
    for line in text.splitlines():
        key, _, value = line.split("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "sitemap" and value:
            maps.append(value)
        elif key == "user-agent":
            if not naming:
                groups.append((set(), []))
            groups[-1][0].add(value.lower())
            naming = True
        elif key in ("allow", "disallow"):
            naming = False
            if groups and value:
                groups[-1][1].append((key == "allow", value))
    return groups, maps


def allowed(groups: list[tuple[set[str], list[tuple[bool, str]]]], bot: str, path: str) -> bool:
    """先找点了名的，没有再看 *。写得最长的那条算数，一样长时许优先。"""
    mine = [r for names, rules in groups if bot.lower() in names for r in rules] if any(bot.lower() in names for names, _ in groups) \
        else [r for names, rules in groups if "*" in names for r in rules]
    hit = [(len(p), ok) for ok, p in mine if _fits(p, path)]
    return max(hit)[1] if hit else True


def _fits(rule: str, path: str) -> bool:
    """* 代表任意几个字，结尾的 $ 代表到此为止。一段一段往后找，不用正则：规则是别人写的，正则会被拖死。"""
    end = rule.endswith("$")
    first, *rest = rule.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    at = len(first)
    for i, part in enumerate(rest):
        if end and i == len(rest) - 1:
            return len(path) - len(part) >= at and path.endswith(part)
        if (found := path.find(part, at)) < 0:
            return False
        at = found + len(part)
    return at == len(path) if end else True


# ---- 网页 ----
def _host(url: str) -> str:
    try:
        u = urlsplit(url)
        return (u.hostname or "").lower().removeprefix("www.") if u.scheme in ("http", "https") else ""
    except ValueError:
        return ""


def _tree(p: fetch.Page) -> Any:
    try:
        return lxml.html.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", _decode(p.html, p.encoding)).replace("\x00", ""))
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        return None


def _types(tree: Any) -> list[str]:
    """JSON-LD 里写了哪几种东西。写坏的不算。"""
    found: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            t = x.get("@type")
            found.extend(str(i) for i in (t if isinstance(t, list) else [t]) if i)
            walk(x.get("@graph"))
    for s in tree.xpath("//script[@type='application/ld+json']/text()"):
        try:
            walk(json.loads(s))
        except (ValueError, RecursionError):
            continue
    return list(dict.fromkeys(found))


def look(p: fetch.Page) -> dict[str, Any]:
    """一个网页读到了什么。"""
    row: dict[str, Any] = {"url": p.url, "status": p.status, "error": p.error or (f"网站返回 {p.status}" if (p.status or 0) >= 400 else ""),
                           "title": "", "summary": "", "chars": 0, "noindex": False, "types": [], "script": False, "text": ""}
    tree = None if row["error"] else _tree(p)
    if tree is None:
        return row
    t = parse_page(p.html, p.encoding)
    robots = " ".join(tree.xpath("//meta[translate(@name,'ROBTS','robts')='robots']/@content")).lower()
    return {**row, "title": t.title, "summary": t.summary, "chars": sum(map(len, t.paragraphs)), "noindex": "noindex" in robots or "none" in robots.split(),
            "types": _types(tree), "script": t.has_script, "text": "\n".join(t.paragraphs)}


def _links(p: fetch.Page, host: str) -> list[str]:
    tree = _tree(p) if p.html else None
    out = []
    for h in tree.xpath("//a/@href") if tree is not None else []:
        try:
            out.append(urljoin(p.url, h).split("#")[0])
        except ValueError:  # 写坏的链接
            continue
    return [u for u in out if _host(u) == host]


def _in_map(p: fetch.Page) -> tuple[list[str], bool]:
    """(里面的网址, 是不是地图的目录)。不解析外部实体。"""
    try:
        root = etree.fromstring(p.html, etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    except (etree.XMLSyntaxError, ValueError):
        return [], False
    if root is None:
        return [], False
    return [u.strip() for u in root.xpath("//*[local-name()='loc']/text()") if u.strip()], etree.QName(root).localname == "sitemapindex"


def _pick(urls: list[str], home: str) -> list[str]:
    """层级浅的先看。图片、压缩包这些不看。"""
    seen = {home.rstrip("/")}
    out = []
    for u in sorted(urls, key=lambda u: (urlsplit(u).path.rstrip("/").count("/"), len(u))):
        if u.rstrip("/") not in seen and not FILES.search(urlsplit(u).path):
            seen.add(u.rstrip("/"))
            out.append(u)
    return out[:MAX_PAGES - 1]


def _found(pages: list[fetch.Page], mapped: list[str], robots: str | None, host: str) -> dict[str, Any]:
    """官网上看到的网址，生成站点地图用（make.py）。带参数的多半是翻页和筛选，不要；robots.txt 不让进的也不要。"""
    groups, _ = rules_of(robots or "")
    links = [u for u in dict.fromkeys(u for p in pages for u in _links(p, host)) if not urlsplit(u).query and allowed(groups, "*", urlsplit(u).path or "/")]
    return {"map": mapped[:MAX_URLS], "links": links[:MAX_URLS], "cut": max(len(mapped), len(links)) > MAX_URLS}


# ---- 合成结论 ----
def _names(rows: list[dict[str, Any]]) -> str:
    return "、".join(urlsplit(r["url"]).path or "/" for r in rows[:4]) + (f" 等 {len(rows)} 页" if len(rows) > 4 else "")


def judge(home: dict[str, Any], pages: list[dict[str, Any]], robots: str | None, lost: bool, maps: int, llms: bool, wrong: list[dict[str, Any]], read: int, facts: int,
          words: list[str], exclude: list[str]) -> list[dict[str, Any]]:
    """state：bad 要先改，warn 最好改，ok 没问题，info 只是告诉你。"""
    out: list[dict[str, Any]] = []

    def say(key: str, label: str, state: str, text: str, fix: str = "") -> None:
        out.append({"key": key, "label": label, "state": state, "text": text, "fix": fix})
    if home["error"]:
        say("open", "首页能不能打开", "bad", home["error"], "请网站的技术同事看看。我们是从服务器访问的，也可能是网站的防护把服务器挡了")
        return out
    secure = home["url"].startswith("https://")
    say("open", "首页能不能打开", "ok" if secure else "warn", "打得开" + ("" if secure else "，但是没有用 https"), "" if secure else "给网站配上证书")

    groups, _ = rules_of(robots or "")
    shut = [b for b in BOTS if not allowed(groups, b, urlsplit(home["url"]).path or "/")]
    key_shut = [b for b in shut if b in HOME_BOTS]
    say("robots", "爬虫能不能进来", "bad" if key_shut else "warn" if shut or lost else "ok",
        "没能读到 robots.txt。有的爬虫读不到它，就整个网站都不进" if lost else f"robots.txt 不让这些爬虫看首页：{'、'.join(f'{b}（{BOTS[b]}）' for b in shut)}" if shut else "没有 robots.txt，等于都让进" if robots is None else f"查了 {len(BOTS)} 家，都让进",
        "请技术同事看看 /robots.txt 为什么打不开" if lost else "在 robots.txt 里去掉对它们的 Disallow。是有意挡的，就不用管" if shut else "")

    good = [p for p in pages if not p["error"]]
    thin = [p for p in good if p["chars"] < MIN_CHARS]
    say("text", "不运行脚本，读不读得到字", "bad" if home in thin else "warn" if thin else "ok",
        f"这几页读到的正文不到 {MIN_CHARS} 个字：{_names(thin)}" if thin else f"看了 {len(good)} 页，首页有 {home['chars']} 个字",
        "把正文直接写进网页源码（服务端渲染），不要等脚本运行后才显示；只有图片的，把图里的字也写成文字" if thin else "")
    if hidden := [p for p in good if p["noindex"]]:
        say("noindex", "让不让收录", "bad", f"这几页写了 noindex，搜索引擎不会收：{_names(hidden)}", "去掉页面里的 noindex。是有意不让收的，就不用管")
    else:
        say("noindex", "让不让收录", "ok", "没有发现 noindex")
    if dead := [p for p in pages if p["error"]]:
        say("dead", "里面的页能不能打开", "warn", f"打不开：{_names(dead)}", "修好，或者从网站地图和导航里去掉")
    say("map", "网站地图", "ok" if maps else "warn", f"里面有 {maps} 个网址" if maps else "没有找到 sitemap.xml", "" if maps else "用本页下面生成的 sitemap.xml，把网址写进 robots.txt")

    same = {t for t, n in Counter(p["title"] for p in good if p["title"]).items() if n > 1}
    vague = [p for p in good if not p["title"] or p["title"] in same]
    say("title", "每页的标题", "warn" if vague else "ok", f"没有标题，或者和别的页一样：{_names(vague)}" if vague else "都有，也没有重复",
        "每页写一个自己的标题：产品名加品牌名，再加这页讲什么" if vague else "")
    if not find_mentions(f"{home['title']} {home['summary']} {home['text']}", words, exclude):
        say("brand", "首页的品牌名", "warn", "首页的文字里没有找到品牌名，可能只写在图片里", "在标题和正文里用文字写出品牌名")
    bare = [p for p in good if not p["summary"]]
    say("summary", "页面简介", "warn" if bare else "ok", f"没有写 description：{_names(bare)}" if bare else "都有", "每页写一两句话的简介" if bare else "")
    types = list(dict.fromkeys(t for p in good for t in p["types"]))
    say("schema", "结构化数据", "ok" if types else "warn", f"写了 {'、'.join(types[:8])}" if types else "没有发现",
        "" if types else "用 JSON-LD 标出公司、产品和文章，本页下面可以生成。它帮搜索引擎认内容，对 AI 引用有没有用，还没有定论")
    if facts:
        say("facts", "和品牌资料对不对得上", "bad" if wrong else "ok", f"有 {len(wrong)} 句和品牌资料对不上" if wrong else f"拿 {facts} 条资料核对了 {read} 句，没有发现对不上的。程序只认得写得直接的说法，没发现不等于都对",
            "看下面列出来的话，改官网，或者改资料" if wrong else "")
    else:
        say("facts", "和品牌资料对不对得上", "info", "品牌资料里还没有确认过的事实，没法核对", "先到「品牌资料 › 知识库」确认一些")
    say("llms", "llms.txt", "info", "有" if llms else "没有。这是写给 AI 看的网站说明，没有查到哪家国内的 AI 说过会读它，有空再做")
    return out


def check(product_id: str, domain: str, user: dict[str, Any], *, get: Any = None) -> dict[str, Any]:
    """查一遍，存下来。最多看 10 页。"""
    get = get or (lambda url, also=(): fetch.fetch_page(url, also=also))
    if domain not in config(product_id)["domains"]:
        raise ValueError("只能查「品牌资料 › 品牌」里填过的官网")
    # 先占住再查：连点两下不会查两遍
    col("settings").update_one({"_id": f"site:{product_id}"}, {"$setOnInsert": {"at": datetime(2000, 1, 1, tzinfo=timezone.utc)}}, upsert=True)
    if not col("settings").update_one({"_id": f"site:{product_id}", "at": {"$lt": _now() - AGAIN_AFTER}}, {"$set": {"at": _now()}}).modified_count:
        raise TooSoon("刚查过，过半分钟再查")

    with ThreadPoolExecutor(5) as pool:
        first = {u: pool.submit(get, f"https://{domain}/{u}", XML if u.endswith("xml") else ("application/octet-stream",)) for u in ("", "robots.txt", "sitemap.xml", "llms.txt")}
        home_page = first[""].result()
        if home_page.error:
            for again in (f"https://www.{domain}/", f"http://{domain}/"):
                if not (other := get(again)).error:
                    home_page = other
                    break
        robots_page, map_page, llms_page = (first[u].result() for u in ("robots.txt", "sitemap.xml", "llms.txt"))
        # 有的网站什么地址都返回首页，所以要看是不是纯文字
        robots = _decode(robots_page.html, robots_page.encoding) if robots_page.status == 200 and "html" not in robots_page.kind else None
        lost = bool(robots_page.error) or (robots_page.status or 0) >= 500
        named = [u for u in rules_of(robots or "")[1] if _host(u) == domain][:1]
        if named and map_page.status != 200 and named[0] != map_page.url:
            map_page = get(named[0], XML)
        urls, is_index = _in_map(map_page) if map_page.status == 200 and map_page.kind in XML else ([], False)
        if is_index:
            parts = [_in_map(p)[0] for p in pool.map(lambda u: get(u, XML), [u for u in urls if _host(u) == domain][:3]) if p.status == 200 and p.kind in XML]
            urls = [u for part in parts for u in part]
        host = _host(home_page.url) or domain
        inside = [u for u in urls if _host(u) == host] or _links(home_page, host)
        rest = list(pool.map(get, _pick(inside, home_page.url))) if not home_page.error else []
    home = look(home_page)
    pages = [home, *map(look, rest)]

    words, exclude = brand_config(product_id)
    wrong, read, facts = wrong_claims(product_id, [(p["url"], f"{p['title']}\n{p['text']}") for p in pages if p["text"]], limit=SENTENCES)
    items = judge(home, pages, robots, lost, len(urls), llms_page.status == 200 and llms_page.kind == "text/plain", wrong, read, facts, words, exclude)
    before = {i["key"]: i["state"] for i in (latest(product_id) or {}).get("items", [])}
    doc = {"check_id": f"sk-{uuid.uuid4().hex[:8]}", "product_id": product_id, "domain": domain, "at": _now(), "by": user.get("username"),
           "items": [{**i, "was": before.get(i["key"])} for i in items], "wrong": wrong[:20],
           "found": _found([home_page, *rest], urls, robots, host),
           "pages": [{k: v for k, v in p.items() if k != "text"} for p in pages]}
    col("site_checks").insert_one(dict(doc))
    audit("site_checked", actor=user, target=domain, detail={"product_id": product_id, "bad": sum(i["state"] == "bad" for i in items), "pages": len(pages)})
    return view(doc)


def view(d: dict[str, Any]) -> dict[str, Any]:
    return {**{k: d[k] for k in ("domain", "by", "items", "wrong", "pages")}, "at": str(d["at"])}


def latest(product_id: str) -> dict[str, Any] | None:
    d = col("site_checks").find_one(live({"product_id": product_id}), sort=[("at", -1)])
    return view(d) if d else None
