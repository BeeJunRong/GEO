"""去哪发：按问题、按平台数引用过的网站和网页，网站资料表，接口和权限。品牌、问题、回答和大部分网站都是虚构的。"""
from __future__ import annotations

import importlib.util
import json
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.collector import doubao
from geo.collector.answers import save_answer
from geo.collector.platforms import channel_of
from geo.db import col
from geo.publish import sites
from geo.report.sources import cited_by_question, main_site, page_key

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("recount_sources", ROOT / "tools" / "recount_sources.py")
recount = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recount)

REAL_SEED = sites.SEED


@pytest.fixture(autouse=True)
def small_seed(monkeypatch):
    """用 3 个网站的小样本，真的那份以后还会加网站。"""
    monkeypatch.setattr(sites, "SEED", ROOT / "tests" / "data" / "site_profiles_small.json")


def test_real_seed_is_usable(monkeypatch):
    """随程序发的那份：每条都存得进去，编号和域名不重复，规则有出处的写了哪天查的。"""
    seeds = json.loads(REAL_SEED.read_text(encoding="utf-8"))
    monkeypatch.setattr(sites, "SEED", REAL_SEED)
    assert len(sites.load()) == len(seeds) == len({s["site_id"] for s in seeds})
    for s in seeds:
        assert sites._clean(s)["domains"] == s["domains"], s["name"]
        assert s["publish"] in sites.PUBLISH and set(s["formats"]) <= set(sites.FORMATS)
        assert bool(s["rule_url"]) == bool(s["rule_checked_on"]), s["name"]


PID, AT = "p-xl", datetime(2026, 12, 20, tzinfo=timezone.utc)
DB, DS, QW = "doubao", "deepseek_api", "qwen_api"


# ---- 哪些算同一个网页 ----

A = "https://a.example/p/1?id=2"


@pytest.mark.parametrize("url", [
    "http://a.example/p/1?id=2", "https://www.A.example/p/1?id=2", "https://a.example:443/p/1/?id=2", "http://a.example:80/p/1?id=2",
    "https://m.a.example/p/1?id=2", "http://wap.a.example/p/1?id=2",
    "https://a.example/p/1?utm_source=x&id=2&UTM_medium=y", "https://a.example/p/1?id=2&spm=a1.b2&gclid=9",
    "https://a.example/p/1?id=2#评论", "https://a.example/p/1?id=2#sec-3.1", "https://a.example/p/1?id=2#:~:text=吸力,很大"])
def test_same_page(url):
    assert page_key(url) == page_key(A)


@pytest.mark.parametrize("url", [
    "https://a.example/p/1", "https://a.example/p/1?id=3", "https://a.example/p/1?id=2&from=share", "https://a.example/p/1?id=2&source=x",
    "https://a.example/P/1?id=2", "https://b.example/p/1?id=2", "https://sub.a.example/p/1?id=2", "https://a.example:8443/p/1?id=2",
    "https://mobile.a.example/p/1?id=2",  # 有的网站拿它放手机频道，不是手机版
    "https://a.example/p/1?id=2#/item/3", "https://a.example/p/1?id=2#!3", "https://a.example/p/1?id=2#id=3", "ftp://a.example/p/1?id=2"])
def test_not_sure_so_kept_apart(url):
    assert page_key(url) and page_key(url) != page_key(A)


@pytest.mark.parametrize("a,b,same", [
    ("https://a.example/词条/除湿机", "https://a.example/%E8%AF%8D%E6%9D%A1/%e9%99%a4%e6%b9%bf%e6%9c%ba", True),
    ("https://a.example/s?k=除湿机", "https://a.example/s?k=%E9%99%A4%E6%B9%BF%E6%9C%BA", True),
    ("https://a.example/#/词条", "https://a.example/#/%E8%AF%8D%E6%9D%A1", True),
    ("https://a.example/除湿机", "https://a.example/%B3%FD%CA%AA%BB%FA", False),  # GBK 的写法，认不准
    ("https://a.example/a/b", "https://a.example/a%2Fb", False), ("https://a.example/s?k=a&b=1", "https://a.example/s?k=a%26b=1", False)])
def test_chinese_and_percent_writing(a, b, same):
    assert (page_key(a) == page_key(b)) is same
    assert (recount.split_url(a) == recount.split_url(b)) is same


def test_mobile_home_page_is_not_the_home_page():
    assert page_key("https://m.a.example/") != page_key("https://a.example/")
    assert page_key("http://a.example") == page_key("https://www.a.example/")


@pytest.mark.parametrize("url", ["https://www.doubao.com/chat/1", "不是网址", "http://[坏的", ""])
def test_not_a_source(url):
    assert page_key(url) is None and main_site(url) is None


@pytest.mark.parametrize("url,want", [("https://m.a.example/x", "a.example"), ("https://wap.a.example", "a.example"), ("https://m.cn/x", "m.cn"),
                                      ("https://www.m.example/x", "m.example"), ("https://mm.a.example/x", "mm.a.example")])
def test_main_site(url, want):
    assert main_site(url) == want


# ---- 怎么数 ----

def _row(qid, platform, *urls, status=None):
    return {"question": None, "snapshot": {"question_id": qid, "platform": platform, "cited_urls": list(urls),
                                           **({"cited_urls_status": status} if status else {})}}


def test_counts_are_answers_not_links():
    rows = [_row("q1", DB, "https://a.example/1", "http://m.a.example/1#x", "https://a.example/2"),
            _row("q1", DB, "https://a.example/1?utm_source=k", "https://b.example/9"),
            _row("q1", DB, status="ok")]
    got = cited_by_question(rows)
    assert got == {("q1", DB): {"asked": 3, "known": 3, "sites": [
        {"site": "a.example", "times": 2, "pages": [{"url": "https://a.example/1", "times": 2}, {"url": "https://a.example/2", "times": 1}]},
        {"site": "b.example", "times": 1, "pages": [{"url": "https://b.example/9", "times": 1}]}]}}


def test_answers_without_source_info_are_not_no_citation():
    got = cited_by_question([_row("q1", DB, "https://a.example/1"), _row("q1", DB, status="unavailable"),
                             _row("q2", DB, status="unavailable"), _row("q3", DB, status="ok")])
    assert (got["q1", DB]["asked"], got["q1", DB]["known"], got["q1", DB]["sites"][0]["times"]) == (2, 1, 1)
    assert got["q2", DB] == {"asked": 1, "known": 0, "sites": []}  # 看不出
    assert got["q3", DB] == {"asked": 1, "known": 1, "sites": []}  # 真的没有引用


def test_doubao_without_links_is_unknown(api, monkeypatch):
    """用采集真正的存法。豆包页面上没抓到来源，分不清是没引用还是没抓到，不能写成「有来源信息、没有引用」。"""
    _question("q1")
    q = col("questions").find_one({"question_id": "q1"})
    for links in ([], [], ["https://www.doubao.com/thread/1"], ["https://a.example/1"]):
        doubao._build_and_save(q, "都不错。", links, 1)
    monkeypatch.setattr(doubao, "_reset_conversation", lambda p: None)
    monkeypatch.setattr(doubao, "_send_question", lambda p, text: None)
    monkeypatch.setattr(doubao, "_extract_answer", lambda p, usage: "都不错。")
    monkeypatch.setattr(doubao, "_screenshot", lambda *a: None)
    for links in ([], ["https://a.example/1"]):  # 任务里采的走这一条
        monkeypatch.setattr(doubao, "_extract_cited", lambda p, links=links: links)
        save_answer(q, doubao._ask(None, {"question_id": "q1", "text": "问", "collect_round": 1}), DB, 1)
    assert [s.get("cited_urls_status") for s in col("eval_snapshots").find().sort("repeat_idx", 1)] == [
        "unavailable", "unavailable", "unavailable", "ok", "unavailable", "ok"]
    col("eval_snapshots").update_many({}, {"$unset": {"cited_urls_status": ""}})  # 以前采的都没有这个字段，也要一样
    got = _where(api)
    assert [(p["asked"], p["known"]) for p in got["platforms"] if p["platform"] == DB] == [(6, 2)]
    c = got["questions"][0]["platforms"][DB]
    assert (c["asked"], c["known"], [(s["site"], s["times"]) for s in c["sites"]]) == (6, 2, [("a.example", 2)])
    assert recount.differences(got, recount.recount(col("eval_snapshots").database, PID)) == []


def test_platforms_and_questions_are_kept_apart():
    got = cited_by_question([_row("q1", DB, "https://a.example/1"), _row("q1", DS, "https://a.example/1"), _row("q2", DB, "https://b.example/1")])
    assert {k: [(s["site"], s["times"]) for s in v["sites"]] for k, v in got.items()} == {
        ("q1", DB): [("a.example", 1)], ("q1", DS): [("a.example", 1)], ("q2", DB): [("b.example", 1)]}


def test_the_address_shown_is_the_one_used_most():
    urls = ["https://m.a.example/1", "https://a.example/1?spm=9", "https://a.example/1?spm=9"]
    [s] = cited_by_question([_row("q1", DB, u) for u in urls])["q1", DB]["sites"]
    assert s["pages"] == [{"url": "https://a.example/1?spm=9", "times": 3}]


# ---- 网站资料表 ----

USER = {"user_id": "u", "username": "小周", "role": "operator"}


def _form(**kw):
    return {"name": "甲社区", "domains": ["a.example"], "publish": "unknown", "how": "", "formats": [], "ad_label": "",
            "rule_url": "", "rule_checked_on": None, "owner": "", **kw}


def test_seed_file():
    seeds = json.loads(sites.SEED.read_text(encoding="utf-8"))
    assert [s["name"] for s in seeds] == ["知乎", "什么值得买", "百度百科"]
    for s in seeds:
        assert set(s) == {"site_id", *sites.FIELDS} and s["publish"] == "unknown"
        assert s["domains"] == [sites.clean_domain(d) for d in s["domains"]] and s["domains"]
        assert set(s["formats"]) <= set(sites.FORMATS)
    assert len({d for s in seeds for d in s["domains"]}) == sum(len(s["domains"]) for s in seeds)


def test_importing_again_keeps_what_people_changed(tmp_path, monkeypatch):
    assert len(sites.load()) == 3
    zhihu = next(p for p in sites.load() if p["site_id"] == "zhihu")
    assert (zhihu["updated_by"], zhihu["updated_at"]) == (None, None)
    sites.save({**{k: zhihu[k] for k in sites.FIELDS}, "publish": "limited", "how": "用自己的账号发回答"}, USER, "zhihu")
    sites.save(_form(), USER)
    seeds = json.loads(sites.SEED.read_text(encoding="utf-8"))
    more = {**seeds[0], "site_id": "b", "name": "乙网", "domains": ["b.example"]}
    clash = {**more, "site_id": "c", "name": "丙网", "domains": ["a.example"]}  # 人已经登记过这个域名
    (tmp_path / "s.json").write_text(json.dumps([*seeds, more, clash], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(sites, "SEED", tmp_path / "s.json")
    for _ in range(2):
        got = {p["name"]: p for p in sites.load()}
        assert set(got) == {"知乎", "什么值得买", "百度百科", "甲社区", "乙网"}
        assert (got["知乎"]["publish"], got["知乎"]["how"], got["知乎"]["updated_by"]) == ("limited", "用自己的账号发回答", "小周")
    assert col("site_profiles").count_documents({}) == 5


def test_longest_suffix_wins():
    of = sites.finder([{"site_id": "bd", "domains": ["baidu.com"]}, {"site_id": "bk", "domains": ["baike.baidu.com"]},
                       {"site_id": "zh", "domains": ["zhihu.com", "zhihu.example"]}])
    for url, want in (("https://baike.baidu.com/item/x", "bk"), ("https://m.baike.baidu.com/item/x", "bk"), ("https://zhidao.baidu.com/q/1", "bd"),
                      ("https://www.baidu.com/x", "bd"), ("https://zhuanlan.zhihu.com/p/1", "zh"), ("https://zhihu.example/p", "zh"),
                      ("https://notzhihu.com/p/1", "notzhihu.com"), ("https://zhihu.com.evil.example/p", "zhihu.com.evil.example"),
                      ("https://www.doubao.com/x", None)):
        assert of(url) == want, url
    assert sites.finder([{"site_id": "bk", "domains": ["baike.baidu.com"]}])("https://zhidao.baidu.com/q/1") == "zhidao.baidu.com"


def test_domains_are_tidied_and_belong_to_one_site():
    p = sites.save(_form(domains=[" https://www.A.example/x?y=1 ", "a.example", "m.b.example"]), USER)
    assert p["rev"] == 1
    assert p["domains"] == ["a.example", "b.example"]
    with pytest.raises(sites.SiteConflict, match="b.example.*甲社区"):
        sites.save(_form(name="乙", domains=["c.example", "b.example"]), USER)
    assert sites.save(_form(domains=["a.example"]), USER, p["site_id"], 1)["domains"] == ["a.example"]  # 改自己的不算重复
    sites.save(_form(name="乙", domains=["b.example"]), USER)


@pytest.mark.parametrize("bad", [{"name": " "}, {"domains": []}, {"domains": ["zhihu"]}, {"domains": ["知乎 网"]}, {"domains": ["www.doubao.com"]},
                                 {"rule_url": "javascript:alert(1)"}, {"rule_url": "a.example/rule"}, {"rule_url": "https://"}])
def test_wrong_input_is_refused(bad):
    with pytest.raises(ValueError):
        sites.save(_form(**bad), USER)
    assert not col("site_profiles").find_one({"updated_by": "小周"})


@pytest.mark.parametrize("suffix", ["com.cn", "https://www.com.cn/x", "net.cn", "gov.cn", "bj.cn", "hk.cn", "公司.cn", "co.uk", "com.hk", "co.jp", "or.jp"])
def test_a_public_suffix_is_not_a_site(suffix):
    """登记了它，下面所有网站都会算到这一条头上。"""
    with pytest.raises(ValueError, match="很多不同的网站"):
        sites.save(_form(domains=["a.example", suffix]), USER)
    zhihu = next(p for p in sites.load() if p["site_id"] == "zhihu")
    with pytest.raises(ValueError, match="很多不同的网站"):
        sites.save({**{k: zhihu[k] for k in sites.FIELDS}, "domains": [suffix]}, USER, "zhihu", zhihu["rev"])


@pytest.mark.parametrize("domain", ["sina.com.cn", "k.sina.com.cn", "sina.cn", "36kr.com", "com.example", "t.cn", "m.cn", "bbc.co.uk", "people.cn", "jd.hk", "例子.cn", "baike.com"])
def test_real_sites_can_still_be_registered(domain):
    assert sites.save(_form(domains=[domain]), USER)["domains"] == [domain]


def test_two_people_adding_the_same_site_at_once(monkeypatch):
    """查的时候还没有，写的时候已经被别人登记了，也不能存成两份。"""
    sites.load()
    before = sites.load()
    sites.save(_form(), USER)
    monkeypatch.setattr(sites, "load", lambda: before)
    with pytest.raises(sites.SiteConflict):
        sites.save(_form(name="甲社区二号"), USER)
    assert col("site_profiles").count_documents({"domains": "a.example"}) == 1


# ---- 接口 ----

@pytest.fixture
def api():
    col("products").insert_many([{"product_id": PID, "name": "星澜", "match": {"names": ["星澜"], "aliases": [], "exclude": ["星澜湾"]}},
                                 {"product_id": "p-other", "name": "晴川"}])
    for role in ("admin", "operator", "editor", "fact_reviewer", "annotator", "client"):
        col("users").insert_one({"user_id": role, "username": f"u-{role}", "role": role, "products": [PID], "password_hash": hash_password("pw")})
    with TestClient(app) as c:
        def call(method, path, role="operator", **kw):
            token = sessions.create_session({"user_id": role})
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def _question(qid, text=None, **kw):
    col("questions").insert_one({"question_id": qid, "text": text or f"问题{qid}", "question_set_version": "formal", "frozen": True,
                                 "product_id": PID, "contains_brand_word": False, **kw})


def _answer(qid, platform, urls=(), text="都不错。", rnd=1, **kw):
    n = col("eval_snapshots").count_documents({"question_id": qid, "platform": platform, "collect_round": rnd})
    col("eval_snapshots").insert_one({
        "question_id": qid, "question_set_version": "formal", "product_id": PID, "platform": platform, "collect_path": channel_of(platform),
        "scoring_eligible": True, "is_sample": False, "raw_answer_full": text, "collected_at": AT, "cited_urls": list(urls),
        "collect_round": rnd, "repeat_idx": n + 1, "cited_urls_status": "ok", "mentions_brand": "首选星澜" in text, **kw})


def _where(api, role="operator", **kw):
    r = api("GET", f"/where?product_id={PID}", role, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_each_platform_uses_its_own_latest_finished_round(api):
    _question("q1")
    _answer("q1", DB, ["https://old.example/1"])
    _answer("q1", DB, ["https://a.example/1"], rnd=2)
    _answer("q1", DB, ["https://half.example/1"], rnd=3)
    _answer("q1", DS, ["https://b.example/1"], rnd=5)
    _answer("q1", QW, ["https://c.example/1"])
    job = {"question_set_version": "formal", "product_id": PID, "job_id": "j"}
    col("collect_jobs").insert_many([{**job, "platform": DB, "collect_round": 3, "status": "running", "job_id": "j1"},
                                     {**job, "platform": QW, "collect_round": 1, "status": "cancelled", "job_id": "j2"}])
    got = _where(api)
    assert {p["platform"]: (p["state"], p["round"], p["asked"], p["known"]) for p in got["platforms"]} == {
        DB: ("ok", 2, 1, 1), DS: ("ok", 5, 1, 1), QW: ("partial", None, 0, 0)}
    assert {s["site"]: s["times"] for s in got["sites"] if s["times"]} == {"a.example": {DB: 1}, "b.example": {DS: 1}}


def test_no_data_says_so(api):
    _question("q1")
    got = _where(api)
    assert {p["state"] for p in got["platforms"]} == {"none"}
    assert got["questions"] == [{"question_id": "q1", "text": "问题q1", "platforms": {
        p: {"asked": 0, "known": 0, "mentioned": 0, "gap": False, "sites": []} for p in (DB, DS, QW)}}]
    assert {s["name"] for s in got["sites"]} == {"知乎", "什么值得买", "百度百科"}


def test_what_is_left_out(api):
    """空回答、示例数据、已删问题、备选题库和别家品牌的回答都不算。"""
    _question("q1")
    _question("q2", deleted_at=AT)
    _answer("q1", DB, ["https://a.example/1"])
    _answer("q1", DB, ["https://empty.example/1"], text="  ")
    _answer("q1", DB, ["https://sample.example/1"], is_sample=True)
    _answer("q1", DB, ["https://gone.example/1"], deleted_at=AT)
    _answer("q1", DB, ["https://other.example/1"], product_id="p-other")
    _answer("q1", DB, ["https://cand.example/1"], question_set_version="candidate")
    _answer("q2", DB, ["https://dead.example/1"])
    got = _where(api)
    assert [q["question_id"] for q in got["questions"]] == ["q1"]
    assert {s["site"] for s in got["sites"] if s["times"]} == {"a.example"}
    assert got["questions"][0]["platforms"][DB]["asked"] == 1


def test_questions_that_never_mention_us_come_first(api):
    for q in ("always", "none-yet", "half", "never"):
        _question(q)
    for text, qid in (("首选星澜。", "always"), ("首选星澜。", "half"), ("星澜湾很美。", "half"), ("星澜湾很美。", "never")):
        _answer(qid, DB, text=text)
    _answer("half", DS, text="没有。")
    got = _where(api)["questions"]
    assert [q["question_id"] for q in got] == ["never", "half", "always", "none-yet"]
    assert [q["platforms"][DB]["mentioned"] for q in got] == [0, 1, 1, 0]


def test_searched_is_not_called_cited(api):
    """通义给的是搜到的网页，不是回答引用的（docs/27 §6.3），接口要说清楚，页面照着写。"""
    assert {p["platform"]: p["sources"] for p in _where(api)["platforms"]} == {DB: "cited", DS: "cited", QW: "searched"}


def test_sites_are_not_ranked_by_adding_platforms_up(api):
    """每家各按自己的次数排，再轮流往下取。加起来排的话，通义搜到的 c 会排到 DeepSeek 引用最多的 a 前面。"""
    _question("q1")
    for urls in (["a", "b"], ["a", "b"], ["a", "d"]):
        _answer("q1", DS, [f"https://{h}.example/1" for h in urls])
    for urls in (["c", "e", "b"], ["c", "e", "b"], ["c", "e"], ["c"], ["c"]):
        _answer("q1", QW, [f"https://{h}.example/1" for h in urls])
    listed = _where(api)["sites"]
    assert [s["site"][0] for s in listed if s["times"]] == ["a", "c", "b", "e", "d"]
    assert [s["name"] for s in listed[5:]] == sorted(["知乎", "什么值得买", "百度百科"])


def test_registered_domains_are_one_site(api):
    _question("q1")
    _answer("q1", DB, ["https://zhuanlan.zhihu.com/p/1", "https://www.zhihu.com/question/2"])
    _answer("q1", DB, ["https://www.zhihu.com/question/2?utm_id=0", "https://zhidao.baidu.com/question/3"])
    got = _where(api)
    [zhihu, zhidao] = got["questions"][0]["platforms"][DB]["sites"]
    assert (zhihu["site"], zhihu["times"]) == ("zhihu", 2)
    assert [(p["url"], p["times"]) for p in zhihu["pages"]] == [("https://www.zhihu.com/question/2", 2), ("https://zhuanlan.zhihu.com/p/1", 1)]
    assert zhidao["site"] == "zhidao.baidu.com"
    top = got["sites"][0]
    assert (top["site"], top["name"], top["times"], top["profile"]["publish"]) == ("zhihu", "知乎", {DB: 2}, "unknown")
    assert next(s for s in got["sites"] if s["site"] == "zhidao.baidu.com")["profile"] is None


def test_writing_needs_a_gap_the_content_page_can_show(api):
    for q in ("q1", "q2"):
        _question(q)
        _answer(q, DB, text="没有。" if q == "q1" else "首选星澜。")
        _answer(q, DS, text="没有。")
    before = {p["platform"]: p for p in _where(api)["platforms"]}
    assert before[DB]["diagnosed_round"] is None
    assert api("POST", f"/diagnose?platform={DB}&product_id={PID}").status_code == 200
    col("gap_reports").insert_one({"report_id": "old", "question_id": "q2", "product_id": PID, "platform": DB, "question_set_version": "formal",
                                   "diagnose_number": 0, "gap_type": "visibility"})  # 以前的诊断查出的，内容页现在看不到
    got = _where(api)
    assert {p["platform"]: p["diagnosed_round"] for p in got["platforms"]} == {DB: 1, DS: None, QW: None}
    flags = {(q["question_id"], p) for q in got["questions"] for p, c in q["platforms"].items() if c["gap"]}
    listed = {(g["question_id"], p) for p in (DB, DS, QW) for g in api("GET", f"/gaps?platform={p}&product_id={PID}", "editor").json()}
    assert flags == {x for x in listed if x[0] != "-"} == {("q1", DB)}


def test_who_can_see_and_change(api):
    want = {"admin": (200, 200), "operator": (200, 200), "editor": (200, 403), "fact_reviewer": (403, 403), "annotator": (403, 403), "client": (403, 403)}
    form = {"name": "甲社区", "domains": ["a.example"]}
    for i, (role, (see, change)) in enumerate(want.items()):
        assert api("GET", f"/where?product_id={PID}", role).status_code == see, role
        assert api("POST", "/where/sites", role, json={**form, "domains": [f"a{i}.example"]}).status_code == change, role
        assert api("PUT", "/where/sites/zhihu", role, json={**form, "domains": ["zhihu.com"], "how": role, "rev": i}).status_code == change, role
    with TestClient(app) as c:
        assert c.get(f"/api/where?product_id={PID}").status_code == 401
    for role in ("operator", "editor"):
        assert api("GET", "/where?product_id=p-other", role).status_code == 403


def test_changes_are_logged_with_before_and_after(api):
    form = {"name": "甲社区", "domains": ["a.example"], "publish": "limited", "formats": ["qa"], "rule_url": "https://a.example/rule",
            "rule_checked_on": "2026-12-23", "owner": "小周"}
    made = api("POST", "/where/sites", json=form).json()
    assert {k: made[k] for k in form} == form and made["updated_by"] == "u-operator"
    changed = api("PUT", f"/where/sites/{made['site_id']}", "admin", json={**form, "publish": "no", "rev": 1}).json()
    assert (changed["publish"], changed["updated_by"]) == ("no", "u-admin")
    assert api("PUT", f"/where/sites/{made['site_id']}", json={**form, "publish": "no", "rev": 2}).json()["updated_by"] == "u-admin"  # 没有改动，不算改过
    logs = list(col("audit_logs").find({"action": {"$regex": "^site_profile"}}))
    assert [(x["action"], x["actor"]["username"], x["target"]) for x in logs] == [
        ("site_profile_added", "u-operator", made["site_id"]), ("site_profile_changed", "u-admin", made["site_id"])]
    assert logs[1]["detail"] == {"name": "甲社区", "before": {"publish": "limited"}, "after": {"publish": "no"}}


def test_a_stale_page_cannot_wipe_what_others_found(api):
    """管理员的页面开着没动，运营先填了查到的规则；管理员再存，不能把它冲掉。"""
    def profile():
        return next(s["profile"] for s in _where(api)["sites"] if s["site"] == "zhihu")

    def form(p, **kw):
        return {**{k: p[k] for k in (*sites.FIELDS, "rev")}, **kw}
    page = profile()
    found = {"publish": "no", "how": "品牌号不能发", "rule_url": "https://a.example/rule", "rule_checked_on": "2026-12-23"}
    first = api("PUT", "/where/sites/zhihu", json=form(page, **found))
    assert first.status_code == 200 and first.json()["rev"] == page["rev"] + 1
    late = api("PUT", "/where/sites/zhihu", "admin", json=form(page, owner="小周"))
    assert late.status_code == 409 and "知乎" in late.json()["detail"] and "u-operator" in late.json()["detail"]
    now = profile()
    assert {k: now[k] for k in found} == found and now["owner"] == ""
    assert api("PUT", "/where/sites/zhihu", "admin", json=form(now, owner="小周")).status_code == 200  # 看过新内容就能改
    now = profile()
    assert {k: now[k] for k in found} == found and now["owner"] == "小周"
    assert col("audit_logs").count_documents({"action": "site_profile_changed"}) == 2
    body = form(now, owner="小王")
    del body["rev"]
    assert api("PUT", "/where/sites/zhihu", json=body).status_code == 422  # 不带版本就不知道旧不旧


def test_two_people_changing_the_same_site_at_once(monkeypatch):
    """查的时候还是旧的，写的时候已经被别人改了，也不能存进去。"""
    before = sites.load()
    zhihu = {k: next(p for p in before if p["site_id"] == "zhihu")[k] for k in sites.FIELDS}
    sites.save({**zhihu, "publish": "no"}, USER, "zhihu", 0)
    monkeypatch.setattr(sites, "load", lambda: before)
    with pytest.raises(sites.SiteConflict):
        sites.save({**zhihu, "owner": "小周"}, USER, "zhihu", 0)
    now = col("site_profiles").find_one({"_id": "zhihu"})
    assert (now["publish"], now["owner"], now["rev"]) == ("no", "", 1)


def test_refused_changes_say_why(api):
    form = {"name": "甲社区", "domains": ["a.example"]}
    r = api("POST", "/where/sites", json={**form, "domains": ["www.zhihu.com"]})
    assert r.status_code == 409 and "知乎" in r.json()["detail"]
    assert api("PUT", "/where/sites/no-such", json={**form, "rev": 0}).status_code == 404
    for bad in ({"domains": ["zhihu"]}, {"rule_url": "javascript:alert(1)"}, {"publish": "maybe"}, {"formats": ["poem"]}, {"rule_checked_on": "昨天"}):
        assert api("POST", "/where/sites", json={**form, **bad}).status_code == 422, bad
    assert col("site_profiles").count_documents({"updated_by": {"$ne": None}}) == 0


# ---- 和独立重数的脚本对一遍 ----

HOSTS = ["zhihu.com", "www.zhihu.com", "m.zhihu.com", "zhuanlan.zhihu.com", "post.smzdm.com", "baike.baidu.com", "zhidao.baidu.com",
         "a.example", "www.a.example", "m.a.example", "wap.a.example", "a.example:443", "a.example:8080", "b.example", "m.b.example",
         "wap.b.example", "mobile.b.example", "www.doubao.com"]
PATHS = ["", "/", "/p/1", "/p/1/", "/P/1", "/p/2"]
QUERIES = ["", "?", "?utm_source=x", "?id=1", "?id=1&utm_medium=y", "?spm=1.2&id=1", "?from=app", "?id=1&from=app"]
ANCHORS = ["", "#评论", "#s1", "#/item/3", "#id=3", "#:~:text=好"]


def _random_data(seed):
    rng = random.Random(seed)
    qids = [f"q{i:02d}" for i in range(12)]
    for i, q in enumerate(qids):
        _question(q, **({"deleted_at": AT} if i == 11 else {}))
    for p in (DB, DS, QW):
        for rnd in (1, 2, 3):
            for q in qids[rng.randrange(3):]:
                for _ in range(rng.randrange(4)):
                    urls = [rng.choice(["http", "https"]) + "://" + "".join(map(rng.choice, (HOSTS, PATHS, QUERIES, ANCHORS))) for _ in range(rng.randrange(7))]
                    unavailable = rng.random() < .15
                    _answer(q, p, [] if unavailable else urls, text=rng.choice(["首选星澜。", "星澜湾很美。", "都不错。", " "]), rnd=rnd,
                            cited_urls_status="unavailable" if unavailable else rng.choice(["ok", None]), is_sample=rng.random() < .05)
    job = {"question_set_version": "formal", "product_id": PID}
    for i, (p, rnd, status) in enumerate([(DB, 3, "running"), (DS, 3, "done"), (DS, 3, "cancelled"), (QW, 3, "cancelled"), (QW, 2, "pending")]):
        col("collect_jobs").insert_one({**job, "platform": p, "collect_round": rnd, "status": status, "job_id": f"j{i}"})


@pytest.mark.parametrize("seed", range(8))
def test_agrees_with_the_independent_recount(api, seed):
    _random_data(seed)
    sites.save(_form(domains=["a.example"]), USER)
    got = _where(api)
    theirs = recount.recount(col("eval_snapshots").database, PID)
    assert sum(len(c["sites"]) for q in theirs["questions"].values() for c in q.values()) > 20
    assert {p: c["round"] for p, c in theirs["platforms"].items()} == {DB: 2, DS: 3, QW: 2}
    assert recount.differences(got, theirs) == []


def test_the_recount_notices_wrong_numbers(api):
    """对得上不等于查得出错，所以把接口结果改错几处再比一遍。"""
    _random_data(1)
    good, theirs = _where(api), recount.recount(col("eval_snapshots").database, PID)

    def cell(d):
        return next(c for q in d["questions"] for c in q["platforms"].values() if c["sites"])

    def site_times(d): cell(d)["sites"][0]["times"] += 1
    def page_times(d): cell(d)["sites"][0]["pages"][0]["times"] += 1
    def page_lost(d): cell(d)["sites"][0]["pages"].pop()
    def site_lost(d): cell(d)["sites"].pop()
    def known(d): cell(d)["known"] -= 1
    def mentioned(d): cell(d)["mentioned"] += 1
    def total(d): d["sites"][0]["times"][DS] = 99
    def rnd(d): d["platforms"][0]["round"] = 1
    def question_lost(d): d["questions"].pop(0)
    def other_page(d): cell(d)["sites"][0]["pages"][0]["url"] += "x"
    for spoil in (site_times, page_times, page_lost, site_lost, known, mentioned, total, rnd, question_lost, other_page):
        bad = json.loads(json.dumps(good))
        spoil(bad)
        assert recount.differences(bad, theirs), spoil.__name__
