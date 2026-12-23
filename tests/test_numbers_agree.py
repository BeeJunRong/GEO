"""几个页面和报表说的是同一件事时，数字和说法要对得上。品牌和数字都是虚构的。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.db import col
from geo.diagnosis.engine import diagnose
from geo.facts.store import DuplicateFact, add_fact, update_fact
from geo.report import client, generator
from geo.scheduler import retest
from geo.scoring.persist import scoring_key
from geo.scoring.r4 import RULE_VERSION
from geo.utils.snapshots import latest_round

PID, BRAND = "p-num", "星澜"
P = {"product_id": PID}
AT = datetime(2026, 12, 21, 17, 30)  # 库里存的是 UTC，北京时间已经是 22 日
LATER = datetime(2027, 1, 1)


@pytest.fixture(autouse=True)
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    col("products").insert_one({"name": BRAND, "match": {"names": [BRAND]}, **P})
    for i in range(1, 7):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问题{i}", "question_set_version": "formal",
                                     "frozen": True, "contains_brand_word": i == 6, "is_control": i == 5, **P})


@pytest.fixture()
def api():
    col("users").insert_one({"user_id": "boss", "username": "boss", "role": "admin", "products": [],
                             "password_hash": hash_password("pw")})
    with TestClient(app) as c:
        token = sessions.create_session({"user_id": "boss"})

        def get(path):
            r = c.get(f"/api{path}{'&' if '?' in path else '?'}product_id={PID}", headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == 200, r.text
            return r.json()
        yield get


def snap(sid, text="推荐星澜。", qid="q1", rnd=1, platform="doubao", at=AT, **kw):
    hit = BRAND in text
    doc = {"_id": sid, "question_id": qid, "question_set_version": "formal", "platform": platform, "collect_round": rnd,
           "collect_path": "c_web" if platform == "doubao" else "official_api", "scoring_eligible": True, "is_sample": False,
           "raw_answer_full": text, "mentions_brand": hit, "brand_rank": 1 if hit else None, "collected_at": at,
           "cited_urls": [], "model_or_product_version": "x", "collect_method": "t", **P, **kw}
    col("eval_snapshots").insert_one(doc)
    return doc


def score(sid, down=False, acc=(), sample=False, **kw):
    """给回答存一份打好的分；down 是打分时模型断了，除了提没提到什么都没测到。"""
    hit = BRAND in col("eval_snapshots").find_one({"_id": sid})["raw_answer_full"]
    dims = {"mention": {"score": float(hit)}}
    if not (hit and down):
        dims |= {"rank_pr": {"score": float(hit), "rank": int(hit)}, "recommend": {"score": .7 * hit, "category": "recommend"}}
    state = "unavailable" if hit and down else "ok"
    col("scores").insert_one({
        "snapshot_id": sid, "rule_version": RULE_VERSION, "brand_word": BRAND, "platform": "doubao", "dimensions": dims,
        "total_score": 0.0 if not hit else 1.0 if down else 0.6, "computed_at": LATER, "tries": 9, "sample_flag": sample,
        "match_key": scoring_key(BRAND, {"names": [BRAND]}), "acc_items": [{"verdict": v, "span": "x"} for v in acc],
        **{f"{k}_status": state for k in ("rank", "recommend", "acc")}, **P, **kw})


def report(**kw):
    r = generator.generate_report("formal", "doubao", language="zh", product_id=PID, **kw)
    html = open(r["html_path"], encoding="utf-8").read()
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<style>.*?</style>", "", html, flags=re.S)))


# ---- 模型断了 ----

@pytest.mark.parametrize("rival", [True, False])
def test_report_says_statements_were_not_checked(rival):
    """没提到品牌的回答本来就没有说法可查，有它在也不能说「没有判出」。"""
    snap("s1")
    score("s1", down=True)
    if rival:
        snap("s2", "云杉。", qid="q2")
        score("s2")
    t = report()
    assert "没有判出说错的内容" not in t and "1 条提到品牌的回答没测到" in t
    assert "0 条回答，1 条没测到" in t and "0/0/0（没测到）" in t


def test_nobody_mentions_us_means_nothing_wrong():
    snap("s1", "云杉。")
    score("s1")
    assert "没有判出说错的内容" in report()


def test_same_answers_do_not_move_the_score_when_the_model_is_down():
    for rnd, down in ((1, 0), (2, 2), (3, 4)):  # 三轮回答一样，第 2 轮断了一半，第 3 轮全断
        for i in range(4):
            snap(f"a{rnd}{i}", qid=f"q{i + 1}", rnd=rnd)
            snap(f"b{rnd}{i}", "云杉。", qid=f"q{i + 1}", rnd=rnd)
            score(f"a{rnd}{i}", down=i < down)
            score(f"b{rnd}{i}")
    rows = {n: generator.collect_run_data("formal", "doubao", product_id=PID, collect_round=n) for n in (1, 2, 3)}
    full, half, none = (generator._stats(rows[n]) for n in (1, 2, 3))
    assert (full["avg_score"], full["pr"], full["rs"]) == (0.3, 0.5, 0.35)
    assert (half["avg_score"], half["pr"], half["rs"]) == (0.3, 0.5, 0.35) and half["avg_score_missing"] == 2
    assert (none["avg_score"], none["pr"], none["rs"], none["mr"]) == (None, None, None, 0.5)
    assert "2 条回答有没测到的项" in report(collect_round=2) and "GEO综合分 没测到" in report(collect_round=3)

    part = retest.run_retest(collect_round=2, product_id=PID)
    assert part["delta_total"] == 0 and part["cur"]["unmeasured"] == 2
    down = retest.run_retest(collect_round=3, product_id=PID)
    assert down["delta_total"] is None and down["delta_mention"] == 0


@pytest.mark.parametrize("base,cur,why", [
    (["on", "on"], ["off", "off"], "文字类说法有没有交给模型核对（GEO_CLAIM_LLM），两轮不一样"),
    (["on", "off"], ["on", "on"], "文字类说法有没有交给模型核对（GEO_CLAIM_LLM），同一轮里就不一样"),
    (["on", "off"], ["on", "off"], "文字类说法有没有交给模型核对（GEO_CLAIM_LLM），同一轮里就不一样"),
    (["on", "on"], ["on", "on"], None), (["off", "off"], ["off", "off"], None)])
def test_scores_made_in_different_ways_are_not_subtracted(base, cur, why):
    """回答一字不差，只是打分时开关不同：综合分变化不能给数，要写明原因。提及率照常比。"""
    for rnd, ways in ((1, base), (2, cur)):
        for i, way in enumerate(ways):
            snap(f"a{rnd}{i}", qid=f"q{i + 1}", rnd=rnd)
            score(f"a{rnd}{i}", claim_mode="single", claim_llm=way)
    c = retest.run_retest(product_id=PID)
    assert c["delta_mention"] == 0 and c["conclusion"]["status"] == "no_control"
    if why:
        assert c["delta_total"] is None and why in c["total_reason"]
    else:
        assert (c["delta_total"], c["total_reason"]) == (0, None)
    assert col("retest_comparisons").find_one({})["total_reason"] == c["total_reason"]


def test_other_way_of_extracting_is_not_subtracted_either():
    for rnd, mode in ((1, "single"), (2, "steps")):
        snap(f"a{rnd}", rnd=rnd)
        score(f"a{rnd}", claim_mode=mode, claim_llm="on")
    c = retest.run_retest(product_id=PID)
    assert c["delta_total"] is None and "GEO_CLAIM_MODE" in c["total_reason"] and "GEO_CLAIM_LLM" not in c["total_reason"]


def test_answers_without_the_brand_or_unmeasured_do_not_block_the_comparison():
    """没提到品牌的、没测到的，没有说法可核对，或者本来就不用来算综合分，开关不同也不影响。"""
    for rnd, other in ((1, "on"), (2, "off")):
        snap(f"a{rnd}", rnd=rnd)
        score(f"a{rnd}", claim_mode="single", claim_llm="on")
        snap(f"b{rnd}", "云杉。", qid="q2", rnd=rnd)
        score(f"b{rnd}", claim_mode="single", claim_llm=other)
        snap(f"c{rnd}", qid="q3", rnd=rnd)
        score(f"c{rnd}", down=True, claim_mode="single", claim_llm=other)
    c = retest.run_retest(product_id=PID)
    assert (c["delta_total"], c["total_reason"]) == (0, None)


# ---- 复测用哪两轮 ----

def _job(rnd, status):
    col("collect_jobs").insert_one({"job_id": f"j{rnd}", "question_set_version": "formal", "platform": "doubao",
                                    "collect_round": rnd, "status": status, **P})


@pytest.mark.parametrize("status", ["cancelled", "running", "queued", "paused"])
def test_retest_skips_a_half_collected_round(status):
    for rnd in (1, 2, 3):
        snap(f"s{rnd}", rnd=rnd)
    snap("sample", rnd=4, is_sample=True)
    snap("gone", rnd=5, deleted_at=AT)
    _job(2, "done")
    _job(3, status)
    c = retest.run_retest(product_id=PID)
    assert (c["base_round"], c["cur_round"]) == (1, 2) and latest_round("formal", "doubao", PID) == 2
    c = retest.run_retest(collect_round=3, product_id=PID)  # 明确指定的照做
    assert (c["base_round"], c["cur_round"]) == (2, 3)


def test_retest_with_one_or_no_finished_round():
    snap("s2", rnd=2)
    _job(2, "running")
    with pytest.raises(ValueError, match="没有采完"):
        retest.run_retest(product_id=PID)
    snap("s1", rnd=1)
    assert retest.run_retest(product_id=PID)["conclusion"]["status"] == "no_base"


def test_client_sees_how_many_questions_are_compared():
    from backend.routers.retest import _for_client
    for rnd, qids in ((1, "12345"), (2, "15")):
        for i in qids:
            snap(f"s{rnd}{i}", qid=f"q{i}", rnd=rnd)
    c = retest.run_retest(product_id=PID)
    c["comparison_id"] = "c"
    assert _for_client(c)["common_questions"] == 2
    c.pop("common_questions")
    assert _for_client(c)["common_questions"] is None  # 早期的记录没有存


# ---- 内部版和客户版、复核队列、抽检页 ----

def test_answers_without_source_info_are_not_counted_as_no_source():
    for i in range(3):
        snap(f"s{i}", cited_urls=["https://a.example/1"])
    snap("s3", cited_urls_status="unavailable")
    snap("b1", qid="q6", cited_urls=["https://a.example/1"])
    t = report()
    assert "a.example 3/3 1/1" in t and "带引用链接的回答：4/4" in t and "另有 1 条没拿到来源数据" in t
    page = open(client.generate_client_report("formal", "doubao", product_id=PID)["html_path"], encoding="utf-8").read()
    assert "3 个回答里，3 个给出了参考链接" in page and page.count("只算没写品牌名的问题") == 2


def test_both_reports_use_the_beijing_date():
    snap("s1")
    assert "采集日期: 2026-12-22" in report()


def test_changed_fact_is_not_reported_as_confirmed():
    """事实改了、别的平台还没重新打分：和复核队列一样写「等重新打分」，不能还写已确认。"""
    from geo.facts.versions import fact_marks
    from geo.verify import queue
    fact = add_fact(BRAND, "星澜精华售价 299 元", "price", "https://a.example", **P)
    snap("s1")
    score("s1")
    s = snap("s2", "星澜精华售价 399 元。", platform="qwen_api")
    doc = {"acc_status": "ok", "brand_word": BRAND, "acc_items": [{
        "category": "价格区间", "claim": "星澜精华售价 399 元", "span": "售价 399 元", "verdict": "contradicted", "fact_id": fact["fact_id"],
        "error_type": "factual", "method": "rule", "basis": fact["fact"]}], **P}
    queue.sync(s, doc, [fact])
    score("s2", acc_items=doc["acc_items"], cited_facts=[[fact["fact_id"], fact_marks([fact])[fact["fact_id"]]]])
    queue.decide(doc["acc_items"][0]["review_id"], "said_wrong", {"username": "u"})
    assert "已确认" in report()
    update_fact(fact["fact_id"], {"fact": "星澜精华售价 399 元"}, {"username": "u"})
    t = report()
    assert "已确认" not in t and "和事实不符" not in t and "等重新打分（不算在上面） 0 1" in t


def test_answer_count_follows_the_human_verdict():
    snap("s1")
    snap("s2", qid="q2")
    score("s1", acc=["supported"])
    score("s2", acc_items=[{"verdict": "contradicted", "span": "x", "review_id": "rq-1"}])
    row = generator.collect_run_data("formal", "doubao", product_id=PID)
    for r in row:
        for i in r["score"]["acc_items"]:
            i["decision"] = {"result": "not_wrong"} if i.get("review_id") else None
    st = generator._stats(row)
    assert (st["n_sup"], st["n_con"], st["acc_qs"]) == (1, 0, 1)
    html = generator.render_html(row, "zh", BRAND, False, {"natural": 2, "branded": 0}, 1)
    assert "0/0/0（1 条人工判为没说错）" in html


def test_old_review_does_not_count_after_rescoring(api):
    for i in range(3):
        snap(f"s{i}")
        at = LATER + timedelta(days=1 if i else -1)  # 第 0 条是看过之后又重新打过分
        score(f"s{i}", sample=True, manual_review={"agree": True, "reviewed_at": at})
    s = api("/inspection/stats")[0]
    assert (s["sampled"], s["reviewed"], s["agree"], s["stale"]) == (3, 2, 2, 1)
    assert {r["snapshot_id"]: r["stale"] for r in api("/inspection")} == {"s0": True, "s1": False, "s2": False}
    assert "抽检还没做完（2/3）" in report()


# ---- 诊断 ----

def _found(**kw):
    return [g["evidence"] for g in diagnose("formal", "doubao", product_id=PID, **kw)["gaps_detail"]]


def test_diagnosis_uses_the_scored_attitude():
    add_fact(BRAND, "星澜是护肤品牌", "claim", "https://a.example", **P)
    text = "首选星澜。云杉的缺点是卡顿、容易翻车，让人失望。"
    snap("s1", text, sentiment="negative", recommend="first")
    snap("s2", text, qid="q2", sentiment="negative")  # 没打过分的不下结论
    assert _found() == []
    snap("s3", "不推荐星澜。", qid="q3", sentiment="neutral", recommend="negative")
    assert _found() == ["对品牌的说法偏负面"]


def test_diagnosis_finds_facts_after_a_rename():
    add_fact(BRAND, "星澜精华售价 299 元", "price", "https://a.example", **P)
    snap("s1", "星澜精华售价 299 元。")
    col("products").update_one(P, {"$set": {"name": "星岚", "match": {"names": ["星岚"], "aliases": [BRAND]}}})
    assert _found() == []
    from geo.rag.index import retrieve
    assert retrieve("星澜精华售价", product_id=PID)
    # 改名以后，查重和冲突也要认得改名前录的
    assert add_fact("星岚", "星澜精华售价 299 元", "price", "https://b.example", **P)["entity"] == BRAND
    other = add_fact("星岚", "星澜精华售价 199 元", "price", "https://b.example", **P)
    assert other["conflict_flag"] is True
    with pytest.raises(DuplicateFact):
        update_fact(other["fact_id"], {"fact": "星澜精华售价 299 元"}, {"username": "u"})


def test_diagnosis_uses_the_price_of_that_day():
    old, new = (add_fact(BRAND, f"星澜精华售价 {n} 元", "price", "https://a.example", **P) for n in (259, 299))
    col("brand_facts").update_one({"fact_id": old["fact_id"]}, {"$set": {"triples.0.valid_to": "2026-12-20"}})
    col("brand_facts").update_one({"fact_id": new["fact_id"]}, {"$set": {"triples.0.valid_from": "2026-12-21"}})
    snap("s1", "星澜精华售价 259 元。", at=datetime(2026, 12, 20, 4))
    assert _found() == []
    snap("s2", "星澜精华售价 259 元。", qid="q2")  # 22 日再这么说就没有依据了
    assert _found() == ["回答里的这些数字在事实库里找不到：259"]


def test_latest_diagnosis_may_have_no_gaps(api, monkeypatch):
    from geo.pipeline.run import run_pipeline
    add_fact(BRAND, "星澜是护肤品牌", "claim", "https://a.example", **P)

    def run(platform, rnd, text):
        snap(f"{platform}{rnd}", text, rnd=rnd, platform=platform)
        run_pipeline("formal", platform, do_collect=False, do_report=False, product_id=PID, collect_round=rnd)
    run("doubao", 1, "云杉。")
    run("qwen_api", 1, "云杉。")
    run("doubao", 2, "推荐星澜。")
    assert api("/gaps") == [] and len(api("/gaps?round=1")) == 1
    rounds = api("/gaps/rounds")
    assert [(r["diagnose_number"], r["collect_round"], r["gaps"]) for r in rounds] == [(3, 2, 0), (1, 1, 1)]
    assert [r["diagnose_number"] for r in api("/gaps/rounds?platform=qwen_api")] == [2]


def test_gaps_without_a_diagnose_run_are_still_listed(api):
    col("gap_reports").insert_one({"report_id": "g", "question_set_version": "formal", "platform": "doubao", "created_at": AT, **P})
    assert len(api("/gaps")) == 1
    assert [(r["diagnose_number"], r["gaps"]) for r in api("/gaps/rounds")] == [(None, 1)]


# ---- 运行页 ----

def test_scoring_progress_counts_this_round_only(api):
    col("eval_runs").insert_one({"eval_run_id": "e", "chain": ["collect", "score"], "question_set_version": "formal", "platform": "doubao", "collect_round": 2,
                                 "status": "running", "started_at": AT - timedelta(hours=1), **P})
    for sid, rnd in (("old", 1), ("new", 2)):
        snap(sid, rnd=rnd, at=AT - timedelta(days=2) if rnd == 1 else AT)
        score(sid)  # 以前那一轮顺带重新打了分
    assert api("/runs/current")["score"]["done"] == 1


# ---- 考试成绩 ----

def test_exam_without_model_is_not_a_zero_score(api):
    def point(value, right, wrong, unavailable):
        return {"value": value, "k": right, "n": right + wrong + unavailable, "ci": [0, .1],
                "items": {"right": right, "wrong": wrong, "unavailable": unavailable}}
    run = {"set": "hard", "product_id": None, "items_sha256": "x"}
    ok, zero = point(.5, 5, 5, 0), point(0.0, 0, 2, 52)
    col("gold_runs").insert_many([
        {**run, "run_id": "r1", "at": AT, "llm": "off", "points": {"mention": ok, "rank": zero, "fact_extract": zero}},
        {**run, "run_id": "r2", "at": LATER, "llm": "on", "points": {"mention": ok, "rank": ok, "fact_verdict": point(0.0, 0, 0, 9)}}])
    on, off = api("/goldset/runs")
    assert off["points"]["mention"]["value"] == .5
    for p in (off["points"]["rank"], off["points"]["fact_extract"], on["points"]["fact_verdict"]):
        assert p["not_measured"] and p["unavailable"] and p["value"] is p["ci"] is p["n"] is None
    assert on["points"]["rank"]["value"] == .5 and not on["points"]["rank"]["not_measured"]
