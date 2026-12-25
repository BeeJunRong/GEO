"""官网检查、爬虫来访、行业模板、问题归组、对外接口。网页是假的，不连外网；品牌是虚构的。"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import open_keys, sessions
from geo.auth.passwords import hash_password
from geo.content.outside import wrong_claims
from geo.db import col
from geo.deploy import check, visits
from geo.diagnosis import fetch
from geo.facts.store import add_fact
from geo.questions import templates
from geo.questions.rules import guess_layer, make_scope, problem

PID, SITE = "p-site", "xinglan.example"
BODY = "星澜咖啡机水箱容量 1.5 升，一次能做六杯。" + "每天用完把水倒掉，晾干再盖上盖子。" * 20


def html(title="星澜咖啡机", body=BODY, head='<meta name="description" content="家用咖啡机">', links=""):
    return f"<html><head><title>{title}</title>{head}</head><body><p>{body}</p>{links}</body></html>"


@pytest.fixture
def web(monkeypatch):
    """假网站：网址 -> (状态, 类型, 内容)。"""
    pages = {f"https://{SITE}/": (200, "text/html", html(links='<a href="/buy">买</a><a href="https://other.example/x">别家</a>')),
             f"https://{SITE}/buy": (200, "text/html", html("在哪里买星澜")),
             f"https://{SITE}/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /admin\n")}
    asked = []

    def get(url, also=(), **_):
        asked.append(url)
        if url not in pages:
            return fetch.Page(url, 404)
        status, kind, text = pages[url]
        return fetch.Page(url, status, text.encode(), "utf-8", kind=kind)
    monkeypatch.setattr(check.fetch, "fetch_page", get)
    get.pages, get.asked = pages, asked
    return get


@pytest.fixture
def api():
    col("products").insert_many([{"product_id": PID, "name": "星澜", "category": "咖啡机", "domains": [SITE]}, {"product_id": "p-b", "name": "青禾"}])
    for name, role, products in (("boss", "admin", []), ("op", "operator", [PID]), ("ed", "editor", [PID]), ("rv", "fact_reviewer", [PID]), ("kh", "client", [PID]), ("other", "operator", ["p-b"])):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": products, "password_hash": hash_password("pw")})
    with TestClient(app) as c:
        def call(method, path, user="op", key=None, **kw):
            token = key or sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def look(api, user="op", domain=SITE):
    col("settings").delete_many({"_id": f"site:{PID}"})  # 不等那半分钟
    r = api("POST", "/site/check", user, json={"product_id": PID, "domain": domain})
    assert r.status_code == 200, r.text
    return {i["key"]: i for i in r.json()["items"]}, r.json()


# ---- 官网检查 ----

def test_good_site(api, web):
    items, r = look(api)
    assert {k for k, i in items.items() if i["state"] == "bad"} == set()
    assert items["robots"]["state"] == items["text"]["state"] == items["open"]["state"] == "ok"
    assert items["map"]["state"] == items["schema"]["state"] == "warn" and items["map"]["fix"]
    assert [p["url"] for p in r["pages"]] == [f"https://{SITE}/", f"https://{SITE}/buy"]  # 别家的网站不去看
    assert api("GET", f"/site?product_id={PID}").json()["check"]["pages"] == r["pages"] and "text" not in r["pages"][0]


@pytest.mark.parametrize("robots,shut", [
    ("User-agent: *\nDisallow: /", 12), ("User-agent: *\nDisallow:", 0), ("User-agent: *\nDisallow: /\nAllow: /$", 0),
    ("User-agent: Bytespider\nUser-agent: GPTBot\nDisallow: / # 不让进", 2), ("User-agent: *\nDisallow: /\n\nUser-agent: baiduspider\nAllow: /", 11),
    ("User-agent: *\nDisallow: /*.php$", 0), ("", 0)])
def test_who_is_shut_out(robots, shut):
    groups, _ = check.rules_of(robots)
    assert sum(not check.allowed(groups, b, "/") for b in check.BOTS) == shut


@pytest.mark.parametrize("rule,path,fits", [
    ("/a", "/abc", True), ("/a$", "/abc", False), ("/a$", "/a", True), ("/*.php$", "/x/y.php", True), ("/*.php$", "/x.php?a=1", False),
    ("/a*b*c", "/a1b2c3", True), ("/a*b", "/ac", False), ("*", "/", True), ("/ab*ab$", "/ab", False)])
def test_rule_patterns(rule, path, fits):
    assert check._fits(rule, path) is fits


def test_nasty_rule_does_not_hang():
    assert not check._fits("/" + "a*" * 2000 + "b", "/" + "a" * 5000)


def test_shut_out_home_bots_is_bad_and_foreign_only_is_a_warning(api, web):
    web.pages[f"https://{SITE}/robots.txt"] = (200, "text/plain", "User-agent: GPTBot\nDisallow: /")
    assert look(api)[0]["robots"]["state"] == "warn"
    web.pages[f"https://{SITE}/robots.txt"] = (200, "text/plain", "User-agent: Bytespider\nDisallow: /")
    robots = look(api)[0]["robots"]
    assert robots["state"] == "bad" and "字节跳动" in robots["text"] and robots["was"] == "warn"
    web.pages[f"https://{SITE}/robots.txt"] = (503, "text/plain", "")
    assert "没能读到" in look(api)[0]["robots"]["text"]
    web.pages[f"https://{SITE}/robots.txt"] = (200, "text/html", html())  # 什么地址都返回首页的网站
    assert "没有 robots.txt" in look(api)[0]["robots"]["text"]


def test_script_only_page_noindex_and_same_titles(api, web):
    web.pages[f"https://{SITE}/"] = (200, "text/html", '<title>首页</title><meta name="robots" content="NOINDEX, follow"><div id="app"></div><script src="a.js"></script>')
    items, _ = look(api)
    assert items["text"]["state"] == items["noindex"]["state"] == "bad" and items["brand"]["state"] == "warn"


def test_site_map_is_used_and_index_is_followed(api, web):
    web.pages[f"https://{SITE}/robots.txt"] = (200, "text/plain", f"Sitemap: https://{SITE}/map-all.xml")
    web.pages[f"https://{SITE}/map-all.xml"] = (200, "text/xml", f"<sitemapindex><sitemap><loc>https://{SITE}/map-1.xml</loc></sitemap></sitemapindex>")
    web.pages[f"https://{SITE}/map-1.xml"] = (200, "application/xml", "<urlset>" + "".join(f"<url><loc>https://{SITE}/p/{i}</loc></url>" for i in range(30)) + "<url><loc>https://other.example/</loc></url></urlset>")
    items, r = look(api)
    assert "31 个" in items["map"]["text"] and len(r["pages"]) == check.MAX_PAGES and items["dead"]["state"] == "warn"
    assert not [u for u in web.asked if "other.example" in u]


def test_bomb_in_site_map_is_harmless():
    bomb = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;"><!ENTITY f SYSTEM "file:///etc/passwd">]><urlset><url><loc>&b;&f;</loc></url></urlset>'
    urls, _ = check._in_map(fetch.Page("u", 200, bomb.encode()))
    assert not any("root:" in u or "aaaa" in u for u in urls)


def test_wrong_numbers_on_the_site_are_found(api, web):
    items, _ = look(api)
    assert items["facts"]["state"] == "info"  # 没有资料，不说「没问题」
    add_fact("星澜", "星澜咖啡机水箱容量 2 升", "spec", "https://example.com/spec", product_id=PID)
    col("brand_facts").update_many({}, {"$set": {"confirmed": True}})
    items, r = look(api)
    assert items["facts"]["state"] == "bad" and "1.5 升" in r["wrong"][0]["said"] and r["wrong"][0]["where"] == f"https://{SITE}/"


def test_unreachable_site_says_so_and_nothing_else(api, monkeypatch):
    monkeypatch.setattr(check.fetch, "fetch_page", lambda url, **k: fetch.Page(url, error="没能连上这个网址"))
    items, _ = look(api)
    assert list(items) == ["open"] and items["open"]["state"] == "bad"


def test_only_our_own_domain_and_not_twice_in_a_row(api, web):
    body = {"product_id": PID, "domain": SITE}
    assert api("POST", "/site/check", json={**body, "domain": "other.example"}).status_code == 422
    assert api("POST", "/site/check", json=body).status_code == 200
    assert api("POST", "/site/check", json=body).status_code == 409


def test_who_can_check(api, web):
    for user in ("rv", "kh", "other"):
        assert api("POST", "/site/check", user, json={"product_id": PID, "domain": SITE}).status_code == 403
        assert api("GET", f"/site?product_id={PID}", user).status_code == 403
    assert look(api, "ed")[0]


def test_fetch_takes_xml_only_when_asked(monkeypatch):
    monkeypatch.setattr(fetch.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))])
    web = httpx.MockTransport(lambda r: httpx.Response(200, headers={"content-type": "application/xml"}, content=b"<urlset/>"))
    assert fetch.fetch_page("https://a.example/s.xml", web).error
    assert fetch.fetch_page("https://a.example/s.xml", web, also=check.XML).html == b"<urlset/>"


# ---- 爬虫来访 ----

LOG = """203.0.113.9 - - [03/Dec/2026:10:00:01 +0800] "GET /buy?phone=13800000000 HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; Bytespider; https://zhanzhang.toutiao.com/)"
203.0.113.9 - - [05/Dec/2026:10:00:01 +0800] "GET /buy HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; bytespider)"
203.0.113.8 - - [04/Dec/2026:10:00:01 +0800] "GET /?q=GPTBot HTTP/1.1" 200 5 "-" "Mozilla/5.0 Chrome/120"
2026-12-06 02:00:00 GET /iis - 203.0.113.7 Mozilla/5.0+(compatible;+Baiduspider/2.0) 200
看不懂的一行
"""


def test_visits_are_counted_without_keeping_people(api):
    r = api("POST", f"/site/visits?product_id={PID}", files={"file": ("access.log", LOG.encode())}).json()
    assert (r["lines"], r["first"], r["last"]) == (4, "2026-12-03", "2026-12-06")
    assert [(b["bot"], b["n"]) for b in r["bots"]] == [("Bytespider", 2), ("Baiduspider", 1)]
    assert r["bots"][0]["paths"] == [{"path": "/buy", "n": 2}] and "GPTBot（OpenAI）" in r["absent"]
    kept = str(list(col("site_visits").find({})) + list(col("audit_logs").find({})))
    assert "203.0.113" not in kept and "13800000000" not in kept
    assert api("GET", f"/site?product_id={PID}").json()["visits"]["lines"] == 4


def test_not_a_log_is_refused(api):
    assert api("POST", f"/site/visits?product_id={PID}", files={"file": ("a.gz", b"\x1f\x8b\x00\xff")}).status_code == 422
    assert not col("site_visits").count_documents({})


def test_huge_line_is_cut():
    assert visits.count(["GET " + "/a" * 10_000 + " Bytespider"])["bots"] == []


# ---- 行业模板 ----

@pytest.mark.parametrize("t", templates._all(), ids=lambda t: t["key"])
def test_every_template_question_passes_our_own_rules(t):
    scope = make_scope(t["example"], [], ["星澜"], [])
    seen, bad = [], []
    for layer, rows in t["questions"].items():
        for row in rows:
            text = row.replace("{品类}", t["example"]).replace("{品牌}", "星澜")
            if why := problem(text, scope, seen):
                bad.append((text, why))
            if (guess := guess_layer(text, scope.words, layer == "G")) not in (None, layer):
                bad.append((text, f"写的是 {layer}，规则看是 {guess}"))
            assert ("{品牌}" in row) == (layer == "G")
            seen.append(text)
    assert not bad
    assert set(t["questions"]) == set("ABCDEFG") and t["avoid"] and t["asks"]


def test_template_goes_to_the_candidate_pool_once(api):
    t = api("GET", f"/questions/templates/appliance?product_id={PID}").json()
    texts = [q["text"] for q in t["questions"]]
    assert not any("{" in x for x in texts) and any("星澜咖啡机" in x for x in texts)
    body = {"product_id": PID, "questions": [*texts[:4], "模板里没有的题"], "avoid": True, "asks": True}
    r = api("POST", "/questions/templates/appliance", json=body).json()
    assert r == {"added": 4, "skipped": 0, "avoid": len(t["avoid"]), "asks": len(t["asks"])}
    [q, *_] = rows = list(col("questions").find({"product_id": PID}))
    assert len(rows) == 4 and (q["question_set_version"], q["frozen"], q["source"], q["group"], q["intent_layer"]) == ("candidate", False, "template", "家电数码", "A")
    assert col("products").find_one({"product_id": PID})["voice"]["avoid"] == [w["text"] for w in t["avoid"]]
    assert col("pending_facts").count_documents({"product_id": PID, "status": "pending"}) == len(t["asks"])
    again = api("POST", "/questions/templates/appliance", json=body).json()
    assert again["added"] == again["avoid"] == 0 and col("pending_facts").count_documents({}) == len(t["asks"])
    assert [q["have"] for q in api("GET", f"/questions/templates/appliance?product_id={PID}").json()["questions"]][:4] == [True] * 4


def test_template_needs_a_category_and_the_right_person(api):
    assert api("GET", "/questions/templates/nope?product_id=" + PID).status_code == 404
    assert api("GET", "/questions/templates/food?product_id=p-b", "other").status_code == 422
    assert api("GET", "/questions/templates", "ed").status_code == 403
    assert api("POST", "/questions/templates/food", "other", json={"product_id": PID, "questions": []}).status_code == 403


# ---- 归组 ----

def test_group_only_touches_our_own_questions(api):
    col("questions").insert_many([{"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal", "frozen": True, "product_id": p, "intent_layer": "A"} for i, p in ((1, PID), (2, PID), (3, "p-b"))])
    assert api("POST", "/questions/group", json={"product_id": PID, "ids": ["q1", "q3"], "group": " 清洗 "}).json() == {"grouped": 1}
    assert [q.get("group", "") for q in api("GET", f"/questions?product_id={PID}").json()] == ["清洗", ""]
    assert "group" not in col("questions").find_one({"question_id": "q3"})
    assert api("POST", "/questions/group", "ed", json={"product_id": PID, "ids": ["q1"], "group": ""}).status_code == 403


# ---- 对外接口 ----

def test_key_reads_only_its_own_brand_and_stops(api):
    made = api("POST", "/open-keys", "boss", json={"product_id": PID, "name": "客户的报表"}).json()
    token = made["token"]
    assert token not in str(list(col("open_keys").find({}))) + str(list(col("audit_logs").find({})))
    now = datetime.now(timezone.utc)
    col("publish_records").insert_many([{"product_id": p, "record_id": p, "published_url": f"https://a.example/{p}", "site": "a.example", "published_at": now, "content": {"title": p}} for p in (PID, "p-b")])
    period = {"kind": "week", "first": "2026-12-07", "last": "2026-12-13"}
    col("report_runs").insert_many([{"product_id": PID, "run_id": s, "period": period, "created_at": now, "headline": s, "review": {"status": s}} for s in ("draft", "approved")])
    assert [a["title"] for a in api("GET", "/open/v1/articles", key=token).json()["articles"]] == [PID]
    assert [r["run_id"] for r in api("GET", "/open/v1/reports", key=token).json()["reports"]] == ["approved"]  # 草稿不给
    v = api("GET", "/open/v1/visibility", key=token)
    assert v.status_code == 200 and v.json()["brand"] == "星澜"
    assert api("GET", f"/questions?product_id={PID}", key=token).status_code == 401  # 别的接口用不了
    assert api("GET", f"/open-keys?product_id={PID}", "boss").json()[0]["last_used"]
    api("POST", f"/open-keys/{made['key_id']}/stop", "boss")
    assert api("GET", "/open/v1/articles", key=token).status_code == 401


def test_key_dies_with_the_brand_and_has_a_limit(api, monkeypatch):
    token = open_keys.add(PID, "x", {"username": "boss"})["token"]
    monkeypatch.setattr(open_keys, "PER_MINUTE", 2)
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(open_keys, "_now", lambda: now)
    assert [api("GET", "/open/v1/reports", key=token).status_code for _ in range(3)] == [200, 200, 429]
    monkeypatch.setattr(open_keys, "_now", lambda: now + timedelta(minutes=1))
    assert api("GET", "/open/v1/reports", key=token).status_code == 200
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": now}})
    assert api("GET", "/open/v1/reports", key=token).status_code == 401


def test_only_admin_makes_keys_and_junk_is_refused(api):
    assert api("POST", "/open-keys", json={"product_id": PID, "name": "x"}).status_code == 403
    for junk in ("x", sessions.create_session(col("users").find_one({"username": "boss"}))):
        assert api("GET", "/open/v1/articles", key=junk).status_code == 401


def test_odd_links_neither_break_the_check_nor_get_listed(api, web):
    web.pages[f"https://{SITE}/"] = (200, "text/html", html(links=f'<a href="http://[x">坏</a><a href="javascript://{SITE}/%0aalert(1)">脚本</a><a href="/buy">买</a>'))
    r = api("POST", "/site/check", json={"product_id": PID, "domain": SITE}).json()
    assert [p["url"] for p in r["pages"]] == [f"https://{SITE}/", f"https://{SITE}/buy"]


def test_very_long_sentence_does_not_hang(api):
    add_fact("星澜", "星澜咖啡机水箱容量 2 升", "spec", "https://example.com/spec", product_id=PID)
    t0 = time.monotonic()
    wrong, read, facts = wrong_claims(PID, [("", "".join(f"{n}元" for n in range(4000)))], limit=400)
    assert facts == 1 and read > 50 and not wrong  # 切成一段一段地看
    assert time.monotonic() - t0 < 10


# ---- 文章里的链接有没有人点 ----

def test_clicks_are_counted_from_where_the_visitor_came(api):
    """不改链接、不跳转：日志里本来就记着访客从哪一页点过来。"""
    home = f"https://{SITE}"
    rec = {"product_id": PID, "published_at": datetime(2026, 12, 1, tzinfo=timezone.utc), "channel": "官网"}
    col("publish_records").insert_many([
        {**rec, "record_id": "a", "published_url": f"{home}/geo-a/", "content": {"title": "咖啡机怎么选"},
         "links": [{"url": f"{home}/buy", "title": "去看看"}, {"url": f"{home}/%E4%BF%9D%E4%BF%AE/", "title": "保修"}, {"url": "https://shop.example/x", "title": "别的网站"}]},
        {**rec, "record_id": "h", "published_url": f"{home}/geo-hub", "links": [], "content": {"title": "专题", "items": [{"url": f"{home}/geo-a/", "title": "咖啡机怎么选"}]}},
        {**rec, "record_id": "none", "published_url": f"{home}/plain", "links": [], "content": {"title": "没有链接的"}},
        {**rec, "record_id": "other", "product_id": "p-b", "published_url": f"{home}/geo-b", "links": [{"url": f"{home}/buy", "title": "别人的"}], "content": {"title": "别的品牌的"}}])

    def line(path, came="-", ua="Mozilla/5.0 Chrome/120"):
        return f'203.0.113.9 - - [05/Dec/2026:10:00:01 +0800] "GET {path} HTTP/1.1" 200 5 "{came}" "{ua}"\n'
    log = "".join([
        line("/geo-a/", f"{home}/geo-hub?phone=13800000000"), line("/geo-a", "https://www.baidu.com/s?wd=x"), line("/geo-a/", ua="Bytespider"),
        line("/buy", f"{home}/geo-a/"), line("/buy?x=1", f"https://www.{SITE}/geo-a"), line("/buy", f"{home}/"), line("/buy", "http://[bad"), line("/buy", f"{home}/geo-a/", "GPTBot"),
        line("/%e4%bf%9d%e4%bf%ae/", f"{home}/geo-a/"), f"2026-12-06 02:00:00 GET /buy - 203.0.113.7 Mozilla/5.0+Chrome {home}/geo-a/ 200\n"])
    r = api("POST", f"/site/visits?product_id={PID}", files={"file": ("access.log", log.encode())}).json()
    assert r["articles"] == [
        {"title": "咖啡机怎么选", "url": f"{home}/geo-a/", "n": 2, "links": [{"title": "去看看", "url": f"{home}/buy", "n": 3}, {"title": "保修", "url": f"{home}/%E4%BF%9D%E4%BF%AE/", "n": 1},
                                                                             {"title": "别的网站", "url": "https://shop.example/x", "n": None}]},
        {"title": "专题", "url": f"{home}/geo-hub", "n": 0, "links": [{"title": "咖啡机怎么选", "url": f"{home}/geo-a/", "n": 1}]}]
    assert r["came_from"] is True
    kept = str(list(col("site_visits").find({})))
    assert "203.0.113" not in kept and "13800000000" not in kept and "baidu.com/s" not in kept


def test_log_without_referrers_says_so_instead_of_zero(api):
    """日志没记来源时，不能说成没有人点。"""
    home = f"https://{SITE}"
    col("publish_records").insert_one({"product_id": PID, "record_id": "a", "published_url": f"{home}/geo-a", "published_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
                                       "content": {"title": "甲"}, "links": [{"url": f"{home}/buy", "title": "去看看"}]})
    log = b'203.0.113.9 - - [05/Dec/2026:10:00:01 +0800] "GET /buy HTTP/1.1" 200 5\n'
    r = api("POST", f"/site/visits?product_id={PID}", files={"file": ("a.log", log)}).json()
    assert r["came_from"] is False and r["articles"][0]["links"][0]["n"] is None
