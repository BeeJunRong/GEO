"""回答浏览、可见度、竞品、来源是谁的。品牌、问题和回答都是虚构的。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.db import col
from geo.report import metrics, rivals
from geo.report.generator import build_report_summary, collect_run_data
from geo.scoring.r4 import RULE_VERSION

PID, AT = "p-xl", datetime(2026, 12, 20, tzinfo=timezone.utc)


def put(qid, text, *, platform="doubao", no=1, repeat=1, rank=None, category="not_mentioned", items=(), urls=(), total=0.5, product_id=PID, scored=True):
    sid = ObjectId()
    col("eval_snapshots").insert_one({
        "_id": sid, "question_id": qid, "question_set_version": "formal", "product_id": product_id, "platform": platform,
        "collect_path": "official_api" if platform.endswith("_api") else "c_web", "scoring_eligible": True, "is_sample": False,
        "collect_round": no, "repeat_idx": repeat, "raw_answer_full": text, "collected_at": AT + timedelta(days=no),
        "cited_urls": list(urls), "cited_urls_status": "ok"})
    if scored:
        hit = "星澜" in text
        dims = {"mention": {"score": float(hit), "weight": .35, "evidence": "e"}}
        if not hit or rank:
            dims["rank_pr"] = {"score": 1.0 if rank else 0.0, "weight": .25, "rank": rank or 0, "order": ["云杉", "星澜"] if rank == 2 else []}
        if category:
            dims["recommend"] = {"score": 0.7, "weight": .25, "category": category}
        col("scores").insert_one({
            "snapshot_id": sid, "product_id": product_id, "platform": platform, "rule_version": RULE_VERSION, "dimensions": dims,
            "rank_status": "ok" if "rank_pr" in dims else "unavailable", "recommend_status": "ok" if category else "unavailable", "acc_status": "ok",
            "acc_items": list(items), "total_score": total, "computed_at": AT})
    return str(sid)


@pytest.fixture(autouse=True)
def library():
    col("products").insert_many([
        {"product_id": PID, "name": "星澜", "match": {"names": ["星澜"], "aliases": ["Xinglan"], "exclude": ["星澜湾"]}},
        {"product_id": "p-b", "name": "青禾"}])
    q = {"product_id": PID, "question_set_version": "formal", "frozen": True, "contains_brand_word": False}
    col("questions").insert_many([
        {**q, "question_id": "q1", "text": "咖啡机怎么挑", "intent_layer": "A"}, {**q, "question_id": "q2", "text": "办公室买什么咖啡机", "intent_layer": "B"},
        {**q, "question_id": "q3", "text": "星澜好不好", "intent_layer": "G", "contains_brand_word": True}])
    for name, role in (("op", "operator"), ("ed", "editor"), ("kehu", "client"), ("other", "operator")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "password_hash": hash_password("pw"),
                                 "products": ["p-b"] if name == "other" else [PID]})


@pytest.fixture
def api():
    with TestClient(app) as c:
        def call(method, path, user="op", **kw):
            token = sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


# ---- 可见度 ----

def test_rates_count_only_what_was_measured():
    put("q1", "推荐星澜", rank=1, category="first")
    put("q1", "云杉和星澜都行", repeat=2, rank=2, category="recommend")
    put("q1", "星澜不好用", repeat=3, category="negative")  # 位次没测到
    put("q2", "云杉不错")
    put("q2", "星澜？", repeat=2, rank=1, category=None)  # 推荐没测到
    put("q3", "星澜很好", rank=1, category="first")  # 题目里带品牌名，不算
    m = metrics.round_metrics("formal", "doubao", 1, PID)
    assert (m["mention"]["k"], m["mention"]["n"]) == (4, 5)
    assert (m["first"]["k"], m["first"]["n"]) == (2, 4)
    assert (m["recommend"]["k"], m["recommend"]["n"]) == (2, 4)
    assert m["tone"] == {"good": 2, "neutral": 0, "bad": 1} and m["unmeasured"] == 2
    assert m["layers"]["A"]["n"] == 3 and m["questions"] == {"q1": [3, 3], "q2": [1, 2]}


def test_same_answers_as_the_report():
    for i in range(1, 6):
        put("q1", "星澜" if i % 2 else "云杉", repeat=i, rank=1 if i % 2 else None)
    summary = build_report_summary(collect_run_data("formal", "doubao", product_id=PID, collect_round=1))
    m = metrics.round_metrics("formal", "doubao", 1, PID)["mention"]
    assert (m["k"], m["n"]) == (summary["k"], summary["n"]) == (3, 5)


def test_saved_numbers_are_reused_until_something_changes(monkeypatch):
    sid = put("q1", "推荐星澜", rank=1, category="first")
    first = metrics.round_metrics("formal", "doubao", 1, PID)
    real = metrics.rows_of
    monkeypatch.setattr(metrics, "rows_of", lambda *a: pytest.fail("没有变化，不该重算"))
    assert metrics.round_metrics("formal", "doubao", 1, PID)["mention"]["k"] == first["mention"]["k"]
    monkeypatch.setattr(metrics, "rows_of", real)
    col("scores").update_one({"snapshot_id": ObjectId(sid)}, {"$set": {"dimensions.mention.score": 0.0, "computed_at": AT + timedelta(days=9)}})
    assert metrics.round_metrics("formal", "doubao", 1, PID)["mention"]["k"] == 0
    col("questions").update_one({"question_id": "q1"}, {"$set": {"deleted_at": AT}})
    assert metrics.round_metrics("formal", "doubao", 1, PID)["mention"]["n"] == 0
    assert col("metric_snapshots").count_documents({}) == 1


def test_visibility_lists_rounds_and_says_why_there_is_nothing(api):
    put("q1", "星澜", rank=1)
    put("q1", "云杉", no=2)
    got = {p["platform"]: p for p in api("GET", f"/visibility?product_id={PID}").json()["platforms"]}
    assert [r["collect_round"] for r in got["doubao"]["rounds"]] == [1, 2] and got["doubao"]["state"] == "ok"
    assert got["deepseek_api"]["state"] == "none" and "kimi_web" not in got


# ---- 竞品 ----

RIVALS = [{"name": "云杉", "aliases": ["Yunshan"], "domains": ["https://www.yunshan.example/"]}, {"name": "松果", "aliases": [], "domains": []}]


def test_rivals_are_found_even_when_we_are_not_mentioned(api):
    assert api("PUT", "/rivals", json={"product_id": PID, "domains": ["xinglan.example"], "rivals": RIVALS}).status_code == 200
    put("q1", "YUNSHAN 和松果都可以")
    put("q1", "先看星澜，再看云杉", repeat=2, rank=1)
    put("q2", "星澜最好", rank=2)  # 打分时抽到的名单里有「云杉」，已经在名单里，不用再建议
    put("q3", "云杉比星澜好", rank=2)
    got = api("GET", f"/rivals?product_id={PID}").json()
    [p] = got["platforms"]
    assert p["asked"] == 3 and p["hits"] == {"云杉": 2, "松果": 1, "": 2} and p["first"] == {"云杉": 1, "": 2}
    assert got["rivals"][0]["domains"] == ["yunshan.example"] and got["suggestions"] == []
    assert got["questions"][0]["text"] == "咖啡机怎么挑"  # 竞品比我们多的排前面


def test_names_seen_in_answers_are_suggested(api):
    put("q1", "云杉和星澜", rank=2)
    assert api("GET", f"/rivals?product_id={PID}").json()["suggestions"] == [{"name": "云杉", "times": 1}]


@pytest.mark.parametrize("rivals_, domains, why", [
    ([{"name": "xinglan"}], [], "已经写在「我们自己」"), ([{"name": "云杉"}, {"name": "松果", "aliases": ["云杉"]}], [], "已经写在「云杉」"),
    ([{"name": "云杉", "domains": ["a.example"]}], ["a.example"], "已经写在「我们自己」"), ([{"name": " "}], [], "不能空"),
    ([{"name": "云"}], [], "只有一个字"), ([{"name": "云杉"}, {"name": "云杉"}], [], "写了两次"), ([], ["com.cn"], "很多不同的网站"),
    ([{"name": f"竞品{i:02d}"} for i in range(21)], [], "最多填")])
def test_bad_lists_are_refused(api, rivals_, domains, why):
    r = api("PUT", "/rivals", json={"product_id": PID, "domains": domains, "rivals": rivals_})
    assert r.status_code == 422 and why in r.json()["detail"]
    assert rivals.config(PID) == {"domains": [], "rivals": []}


# ---- 回答浏览 ----

def test_browse_and_filter(api):
    bad = put("q1", "星澜不好用", rank=1, category="negative", items=[{"verdict": "contradicted", "claim": "c", "span": "不好用", "category": "口碑"}])
    put("q2", "云杉不错", no=1)
    put("q2", "云杉", no=1, platform="deepseek_api")
    put("q1", "旧的一轮", no=1, repeat=9)
    got = api("GET", f"/answers?product_id={PID}").json()
    assert got["platform"] == "doubao" and got["round"] == 1 and got["counts"] == {"all": 3, "hit": 1, "miss": 2, "bad": 1, "wrong": 1}
    assert [i["snapshot_id"] for i in api("GET", f"/answers?product_id={PID}&show=bad").json()["items"]] == [bad]
    assert len(api("GET", f"/answers?product_id={PID}&text=云杉").json()["items"]) == 1
    assert len(api("GET", f"/answers?product_id={PID}&platform=deepseek_api").json()["items"]) == 1
    assert api("GET", f"/answers?product_id={PID}&show=nope").status_code == 422
    assert api("GET", "/answers?product_id=p-b", "other").json()["items"] == []


def test_pages(api):
    for i in range(45):
        put("q1", f"第 {i} 条", repeat=i + 1)
    got = api("GET", f"/answers?product_id={PID}&page=3").json()
    assert got["pages"] == 3 and len(got["items"]) == 5
    assert api("GET", f"/answers?product_id={PID}&page=99").json()["page"] == 3


def test_detail_marks_do_not_overlap(api):
    rivals.save(PID, ["xinglan.example"], RIVALS, {"username": "op"})
    text = "先看星澜，水箱 3 升。星澜湾是小区。云杉也行。"
    sid = put("q1", text, rank=1, category="recommend", urls=["https://m.xinglan.example/a", "https://b.example/1", "https://shop.yunshan.example/"],
              items=[{"verdict": "contradicted", "claim": "水箱 3 升", "span": "星澜，水箱 3 升", "category": "规格"}])
    got = api("GET", f"/answers/{sid}").json()
    assert [(m["kind"], text[m["start"]:m["end"]]) for m in got["marks"]] == [("wrong", "星澜，水箱 3 升"), ("rival", "云杉")]
    assert [(u["owner"] or {}).get("kind") for u in got["urls"]] == ["own", None, "rival"]
    assert [p["label"] for p in got["score"]["parts"]] == ["提到没有", "第几个被说到", "推荐不推荐", "说得对不对"] and got["score"]["parts"][3]["score"] is None


def test_answers_are_kept_inside_the_brand(api):
    sid = put("q1", "星澜", rank=1)
    assert api("GET", f"/answers/{sid}", "other").status_code == 403
    assert api("GET", f"/answers/{sid}", "kehu").status_code == 403
    assert api("GET", "/answers/abc").status_code == 404 and api("GET", f"/answers/{ObjectId()}").status_code == 404
    for path in ("answers", "visibility", "rivals"):
        assert api("GET", f"/{path}?product_id={PID}", "other").status_code == 403
        assert api("GET", f"/{path}?product_id={PID}", "kehu").status_code == 403
    assert api("PUT", "/rivals", "ed", json={"product_id": PID}).status_code == 403


# ---- 引用的网站是谁的 ----

def test_where_says_whose_site_it_is(api):
    rivals.save(PID, ["xinglan.example"], RIVALS, {"username": "op"})
    col("publish_records").insert_one({"record_id": "r1", "product_id": PID, "published_url": "https://zhuanlan.zhihu.com/p/1?utm_source=x"})
    put("q1", "a", urls=["https://www.xinglan.example/x", "https://xinglan.example/y", "https://zhuanlan.zhihu.com/p/1"])
    put("q2", "b", urls=["https://yunshan.example/", "https://zhuanlan.zhihu.com/p/2"])
    got = api("GET", f"/where?product_id={PID}").json()
    assert next(p for p in got["platforms"] if p["platform"] == "doubao")["whose"] == {"own": 1, "article": 1, "rival": 1}
    owner = {s["site"]: (s["owner"] or {}).get("kind") for s in got["sites"] if s["times"]}
    assert owner["xinglan.example"] == "own" and owner["yunshan.example"] == "rival" and owner["zhihu"] is None


def test_common_rounds_and_metric_evidence(api):
    put("q1", "星澜", rank=1, category="first")
    put("q2", "云杉")
    put("q1", "云杉", no=2)
    for n, scope in [(1, "standard"), (2, "priority")]:
        col("collect_jobs").insert_one({"platform": "doubao", "question_set_version": "formal",
                                        "product_id": PID, "collect_round": n, "scope": scope, "status": "done"})
    url = f"/visibility?product_id={PID}&common=true"
    rounds = next(p["rounds"] for p in api("GET", url).json()["platforms"] if p["platform"] == "doubao")
    assert [r["scope"] for r in rounds] == ["standard", "priority"]
    assert [r["mention"]["n"] for r in rounds] == [1, 1]
    for metric in ("mention", "first", "recommend"):
        path = f"/visibility/samples?product_id={PID}&common=true&platform=doubao&collect_round=1&metric={metric}"
        result = api("GET", path).json()
        assert result["n"] == rounds[0][metric]["n"] == len(result["items"])
        assert result["k"] == rounds[0][metric]["k"] == sum(i["hit"] for i in result["items"])
        assert api("GET", path, user="other").status_code == 403
        assert api("GET", "/answers/" + result["items"][0]["id"]).json()["text"] == "星澜"


def test_matrix_pages_do_not_split_repeats(api):
    for n in range(13):
        qid = f"matrix-{n:02d}"
        col("questions").insert_one({"product_id": PID, "question_set_version": "formal",
                                     "question_id": qid, "text": qid, "frozen": True})
        for rep in range(1, 4):
            put(qid, "星澜" if rep == 1 else "其他", repeat=rep)
    url = f"/answers?product_id={PID}"
    base = api("GET", url).json()
    a, b = [api("GET", url + f"&matrix=true&page={p}").json() for p in (1, 2)]
    assert len(base["items"]) == 20
    assert a["counts"] == b["counts"] == base["counts"]
    assert [len(a["items"]), len(b["items"])] == [36, 3]
    assert not {i["question_id"] for i in a["items"]} & {i["question_id"] for i in b["items"]}
    assert len(api("GET", url + "&matrix=true&show=miss").json()["items"]) == 24
    for user in ("other", "kehu"):
        assert api("GET", url + "&matrix=true", user=user).status_code in (403, 404)
