"""给官网生成站点地图、结构化数据和 llms.txt（docs/31 §6.5）。网页是假的，品牌是虚构的。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import pytest
from lxml import etree

from geo.db import col
from geo.deploy import make
from geo.facts.store import add_fact
from tests.test_site import PID, SITE, api, html, web  # noqa: F401

HOME = f"https://{SITE}/"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def published(url=f"{HOME}news/1", title="咖啡机怎么选", **more):
    col("publish_records").insert_one({"record_id": f"pub-{url}", "product_id": PID, "published_url": url, "channel": "官网",
                                       "published_at": datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc),
                                       "content": {"title": title, "summary": "看水箱大小。", "body_paragraphs": ["……"]}, **more})


def files(api, want=200, domain=SITE, user="op"):  # noqa: F811
    r = api("GET", f"/site/files?product_id={PID}&domain={domain}", user)
    assert r.status_code == want, r.text
    return {f["name"]: f for f in r.json()["files"]} if want == 200 else r.json()["detail"]


def checked(api):  # noqa: F811
    assert api("POST", "/site/check", json={"product_id": PID, "domain": SITE}).status_code == 200


def locs(f):
    return [x.text for x in etree.fromstring(f["text"].encode()).findall("s:url/s:loc", NS)]


def ld(f):
    """每一段脚本里的内容，照浏览器的办法切。"""
    return [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', f["text"], re.S)]


def test_must_be_checked_first(api):  # noqa: F811
    assert "先查一遍" in files(api, 409)


def test_site_map_has_pages_seen_on_the_site_and_what_we_published(api, web):  # noqa: F811
    web.pages[HOME] = (200, "text/html", html(links='<a href="/buy">买</a><a href="/buy#a">买</a><a href="/list?page=2">翻页</a><a href="/admin/x">后台</a>'
                                                    '<a href="/a.pdf">册子</a><a href="/gone">没了</a><a href="https://other.example/x">别家</a>'))
    checked(api)
    published()
    f = files(api)["sitemap.xml"]
    assert locs(f) == [HOME, f"{HOME}buy", f"{HOME}news/1"], "带参数的、robots 不让进的、打不开的、别家的、文件都不要"
    assert "<lastmod>2026-12-20</lastmod>" in f["text"] and f["count"] == 3 and "没有逐个打开" in f["how"]


def test_noindex_page_stays_out(api, web):  # noqa: F811
    web.pages[f"{HOME}buy"] = (200, "text/html", html(head='<meta name="robots" content="noindex">'))
    checked(api)
    assert locs(files(api)["sitemap.xml"]) == [HOME]


def test_existing_map_only_gets_what_is_missing(api, web):  # noqa: F811
    web.pages[f"{HOME}sitemap.xml"] = (200, "application/xml", f"<urlset><url><loc>{HOME}</loc></url><url><loc>{HOME}buy</loc></url></urlset>")
    checked(api)
    assert not {"sitemap.xml", "sitemap-geo.xml"} & set(files(api)), "没有漏的就不用做"
    published()
    published(f"{HOME}buy")
    got = files(api)
    assert "sitemap.xml" not in got and locs(got["sitemap-geo.xml"]) == [f"{HOME}news/1"] and "robots.txt" in got["sitemap-geo.xml"]["how"]


def test_addresses_are_escaped(api, web):  # noqa: F811
    checked(api)
    published(f"{HOME}a&b<c")
    assert f"{HOME}a&b<c" in locs(files(api)["sitemap.xml"])


def test_structured_data_comes_from_confirmed_facts_only(api, web):  # noqa: F811
    col("products").update_one({"product_id": PID}, {"$set": {"match": {"names": ["星澜"], "aliases": ["XINGLAN"]}}})
    add_fact("星澜咖啡机", "星澜咖啡机水箱容量 1.5 升", "spec", f"{HOME}buy", product_id=PID)
    add_fact("星澜咖啡机", "星澜咖啡机售价 299 元", "price", f"{HOME}buy", product_id=PID)
    maybe = add_fact("星澜磨豆机", "星澜磨豆机容量 300 克", "spec", f"{HOME}buy", product_id=PID)
    col("brand_facts").update_one({"fact_id": maybe["fact_id"]}, {"$set": {"confirmed": False}})
    checked(api)
    published()
    org, site, product, article = ld(files(api)["structured-data.html"])
    assert org["@type"] == "Organization" and org["name"] == "星澜" and org["alternateName"] == ["XINGLAN"] and org["url"] == HOME
    assert site["@type"] == "WebSite" and site["publisher"]["@id"] == org["@id"]
    assert product["@type"] == "Product" and product["name"] == "星澜咖啡机" and product["brand"]["name"] == "星澜"
    assert [(p["name"], p["value"].lower()) for p in product["additionalProperty"]] == [("水箱容量", "1500ml")]
    assert "299" not in json.dumps(product) and "offers" not in product
    assert article["@type"] == "Article" and article["headline"] == "咖啡机怎么选" and article["url"] == f"{HOME}news/1"
    assert article["datePublished"] == "2026-12-20" and article["author"]["name"] == "星澜"


def test_script_cannot_be_closed_from_inside(api, web):  # noqa: F811
    checked(api)
    published(title="</script><script>alert(1)</script>")
    f = files(api)["structured-data.html"]
    assert ld(f)[-1]["headline"] == "</script><script>alert(1)</script>" and "alert(1)</script>" not in f["text"]


def test_llms_txt(api, web):  # noqa: F811
    add_fact("星澜咖啡机", "星澜咖啡机水箱容量 1.5 升", "spec", f"{HOME}buy", product_id=PID)
    add_fact("星澜咖啡机", "星澜咖啡机售价 299 元", "price", f"{HOME}buy", product_id=PID)
    checked(api)
    published(title="怎么选[上]\n下")
    f = files(api)["llms.txt"]
    lines = f["text"].splitlines()
    assert lines[0] == "# 星澜" and "> 家用咖啡机" in lines
    assert "- 星澜咖啡机水箱容量 1.5 升" in lines and "299" not in f["text"]
    assert f"- [在哪里买星澜]({HOME}buy): 家用咖啡机" in lines
    assert f"- [怎么选(上) 下]({HOME}news/1): 看水箱大小。" in lines
    assert "没有查到" in f["how"]


def test_deleted_other_site_and_placeholder_records_are_left_out(api, web):  # noqa: F811
    checked(api)
    published(f"{HOME}gone", deleted_at=datetime.now(timezone.utc))
    published("https://zhihu.example/p/1")
    published(f"dryrun://{SITE}/x", channel="dryrun")
    got = files(api)
    assert locs(got["sitemap.xml"]) == [HOME, f"{HOME}buy"] and "zhihu" not in "".join(f["text"] for f in got.values())


def test_who_can_make_files(api, web):  # noqa: F811
    checked(api)
    assert files(api, user="ed")
    for user in ("rv", "kh", "other"):
        assert api("GET", f"/site/files?product_id={PID}&domain={SITE}", user).status_code in (403, 404)
    assert "只能" in files(api, 422, domain="other.example")


def test_unreachable_home_page_gets_no_files(api, web):  # noqa: F811
    web.pages.clear()
    checked(api)
    assert "首页" in files(api, 409)


def test_check_does_not_send_the_address_list_to_the_page(api, web):  # noqa: F811
    r = api("POST", "/site/check", json={"product_id": PID, "domain": SITE}).json()
    assert "found" not in r and "found" in col("site_checks").find_one({})


@pytest.mark.parametrize("n", [make.MAX_URLS + 5])
def test_very_big_site_is_cut_and_says_so(api, web, n):  # noqa: F811
    web.pages[HOME] = (200, "text/html", html(links="".join(f'<a href="/p{i}">x</a>' for i in range(n))))
    checked(api)
    f = files(api)["sitemap.xml"]
    assert f["count"] <= make.MAX_URLS and "不全" in f["how"]


def test_brand_itself_is_not_written_as_a_product(api, web):  # noqa: F811
    """资料的主体填的是品牌名，看不出讲哪个产品，不生成产品数据。llms.txt 里照样有这条资料。"""
    col("products").update_one({"product_id": PID}, {"$set": {"match": {"names": ["星澜"], "aliases": ["XINGLAN"]}}})
    add_fact("星澜", "星澜咖啡机水箱容量 1.5 升", "spec", f"{HOME}buy", product_id=PID)
    checked(api)
    made = files(api)
    assert [x["@type"] for x in ld(made["structured-data.html"])] == ["Organization", "WebSite"]
    assert "水箱容量 1.5 升" in made["llms.txt"]["text"]
