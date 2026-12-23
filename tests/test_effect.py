"""发完盯结果：发出去的内容有没有被引用，对应的问题提到率怎么变。docs/09 §2.1。品牌、网站、问题和回答都是虚构的。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.report.effect import published

PID, DB, DS, QW = "p-xl", "doubao", "deepseek_web", "qwen_web"
OUT = datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)  # 发布时间
BEFORE, AFTER = OUT - timedelta(days=5), OUT + timedelta(days=5)
PAGE = "https://a.example/post/8?id=2"


@pytest.fixture(autouse=True)
def library():
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    for i, kw in enumerate(({}, {}, {"is_control": True}, {"is_control": True}, {"contains_brand_word": True}), 1):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问题{i}", "question_set_version": "formal", "frozen": True,
                                     "product_id": PID, **kw})


def _ask(qid, rnd, at, hits=0, n=5, platform=DB, urls=(), status="ok", **kw):
    """问 n 次，前 hits 次提到品牌；urls 是第几次引用了什么。"""
    for i in range(n):
        col("eval_snapshots").insert_one({
            "question_id": qid, "question_set_version": "formal", "platform": platform, "collect_round": rnd, "product_id": PID,
            "collect_path": "c_web", "scoring_eligible": True, "is_sample": False, "repeat_idx": i + 1, "collected_at": at,
            "raw_answer_full": "星澜不错" if i < hits else "别的牌子", "cited_urls": [urls[i]] if i < len(urls) else [],
            "cited_urls_status": status, "collect_method": "manual_import", **kw})


def _publish(rid="pub1", url=PAGE, qid="q1", at=OUT, **kw):
    col("content_drafts").insert_one({"draft_id": f"d-{rid}", "product_id": PID, "title": f"文章{rid}", "question_id": qid})
    col("publish_records").insert_one({"record_id": rid, "draft_id": f"d-{rid}", "rev": 1, "product_id": PID, "channel": "知乎",
                                       "published_url": url, "published_at": at, "owner": "甲", **kw})


def _one(rid="pub1"):
    return next(r for r in published("formal", product_id=PID)["records"] if r["record_id"] == rid)


def _seen(rec, platform=DB, rnd=2):
    return next((c for c in rec["cited"] if (c["platform"], c["round"]) == (platform, rnd)), None)


# ---- 有没有被引用 ----

def test_same_article_is_found_whatever_was_added_to_the_link():
    _publish()
    _ask("q1", 1, BEFORE, urls=[PAGE] * 5)
    _ask("q1", 2, AFTER, urls=[PAGE + "&utm_source=doubao", "https://m.a.example/post/8?id=2#评论", "https://a.example/post/9?id=2"])
    _ask("q2", 2, AFTER, urls=["http://www.a.example/post/8/?id=2"])  # 不是它对应的问题，也要算
    rec = _one()
    assert (rec["title"], rec["channel"], rec["url"], rec["site"]) == ("文章pub1", "知乎", PAGE, "a.example")
    c = _seen(rec)
    assert (c["state"], c["asked"], c["known"], c["hits"]) == ("cited", 10, 10, 3)
    assert [(q["question_id"], q["hits"], q["asked"]) for q in c["questions"]] == [("q1", 2, 5), ("q2", 1, 5)]
    assert _seen(rec, rnd=1) is None  # 发布前问的一条都不算


@pytest.mark.parametrize("ours", ["https://a.example/item/除湿机/77?k=静音", "https://a.example/item/%E9%99%A4%E6%B9%BF%E6%9C%BA/77?k=%E9%9D%99%E9%9F%B3"])
def test_chinese_in_the_link_can_be_written_two_ways(ours):
    _publish(url=ours)
    _ask("q1", 2, AFTER, urls=["https://a.example/item/除湿机/77?k=静音", "https://a.example/item/%e9%99%a4%E6%B9%BF%E6%9C%BA/77?k=%E9%9D%99%E9%9F%B3&utm_source=x",
                               "https://a.example/item/加湿器/77?k=静音"])
    assert _seen(_one())["hits"] == 2


def test_answers_asked_before_publishing_are_left_out_of_a_mixed_round():
    _publish()
    _ask("q1", 1, BEFORE, urls=[PAGE] * 5)
    _ask("q2", 1, AFTER, urls=[PAGE])
    c = _seen(_one(), rnd=1)
    assert (c["asked"], c["hits"]) == (5, 1)


def test_no_source_info_is_not_not_cited():
    _publish()
    _ask("q1", 2, AFTER, status="unavailable")
    assert (_seen(_one())["state"], _seen(_one())["known"]) == ("unknown", 0)
    _ask("q2", 2, AFTER, n=2)
    c = _seen(_one())
    assert (c["state"], c["asked"], c["known"], c["hits"]) == ("not_cited", 7, 2, 0)


def test_searched_is_never_called_cited():
    _publish()
    _ask("q1", 1, AFTER, platform=QW, urls=[PAGE])
    assert _seen(_one(), QW, 1)["state"] == "searched"
    _publish("pub2", "https://b.example/1")
    assert _seen(_one("pub2"), QW, 1)["state"] == "not_searched"


def test_each_platform_and_round_stands_alone():
    _publish()
    _ask("q1", 2, AFTER, urls=[PAGE])
    _ask("q1", 3, AFTER + timedelta(days=1))
    _ask("q1", 1, AFTER, platform=DS, urls=[PAGE] * 4)
    rec = _one()
    assert {(c["platform"], c["round"]): c["hits"] for c in rec["cited"]} == {(DB, 3): 0, (DB, 2): 1, (DS, 1): 4}
    assert all(c["manual"] for c in rec["cited"])


def test_unfinished_round_and_other_brands_are_not_used():
    _publish()
    _ask("q1", 2, AFTER, urls=[PAGE])
    col("collect_jobs").insert_one({"job_id": "j", "status": "running", "question_set_version": "formal", "platform": DB, "product_id": PID, "collect_round": 2})
    _ask("q1", 5, AFTER, urls=[PAGE], platform=DS, product_id="p-ys")
    assert _one()["cited"] == []


def test_what_counts_as_published():
    _publish()
    _publish("dry", "dryrun://published/d1", channel="dryrun")
    _publish("bad", "javascript:alert(1)")
    _publish("gone", deleted_at=OUT)
    _publish("ys", product_id="p-ys")
    assert [r["record_id"] for r in published("formal", product_id=PID)["records"]] == ["pub1"]


def test_short_records_still_work():
    """早期记录没有版本、草稿也删了。"""
    col("publish_records").insert_one({"record_id": "old", "draft_id": "gone", "product_id": PID, "channel": "官网", "published_url": PAGE,
                                       "published_at": OUT.replace(tzinfo=None), "owner": "甲"})
    assert (_one("old")["title"], _one("old")["question_ids"]) == ("", [])


# ---- 提到率怎么变 ----

def _rounds(q1=(0, 10), control=(2, 2), n=10, platform=DB):
    for rnd, at, i in ((1, BEFORE, 0), (2, AFTER, 1)):
        _ask("q1", rnd, at, q1[i], n, platform)
        _ask("q2", rnd, at, 0, n, platform)
        _ask("q3", rnd, at, control[i], n, platform)
        _ask("q5", rnd, at, n, n, platform)


def _change(rec, platform=DB):
    return next(c for c in rec["change"] if c["platform"] == platform)


def test_change_uses_the_article_questions_and_the_control_questions():
    _publish()
    _rounds()
    c = _change(_one())
    assert (c["base"]["round"], c["base"]["k"], c["base"]["n"]) == (1, 0, 10) and (c["cur"]["round"], c["cur"]["k"], c["cur"]["n"]) == (2, 10, 10)
    assert (c["control"]["base"]["k"], c["control"]["cur"]["n"]) == (2, 10)
    assert c["conclusion"]["status"] == "changed"


def test_control_moving_too_is_not_our_effect():
    _publish()
    _rounds(control=(0, 10))
    assert _change(_one())["conclusion"]["status"] == "unchanged"


@pytest.mark.parametrize("q1_n,control_n", [(9, 10), (10, 9), (1, 1)])
def test_too_few_answers_says_cannot_tell(q1_n, control_n):
    _publish()
    for rnd, at, hits in ((1, BEFORE, 0), (2, AFTER, 99)):
        _ask("q1", rnd, at, hits, q1_n)
        _ask("q3", rnd, at, 0, control_n)
    c = _change(_one())
    assert c["conclusion"]["status"] == "too_few" and "看不出来" in c["conclusion"]["text"] and c["cur"]["k"] == q1_n


def test_no_round_before_or_after_is_told():
    _publish()
    _ask("q1", 1, BEFORE, n=10)
    assert "发布之后" in _change(_one())["conclusion"]["text"]
    col("eval_snapshots").delete_many({})
    _ask("q1", 1, AFTER, n=10)
    c = _change(_one())
    assert "发布之前" in c["conclusion"]["text"] and c["conclusion"]["status"] == "no_base" and c["base"] is None


def test_a_round_across_the_publish_time_is_not_compared():
    _publish()
    _rounds()
    _ask("q1", 3, BEFORE, 10, 5)
    _ask("q1", 3, AFTER, 10, 5)
    c = _change(_one())
    assert (c["base"]["round"], c["cur"]["round"]) == (1, 2)


def test_brand_question_and_spent_control_are_not_counted():
    """文章写的是含品牌名的问题，比不出来；写到了对照题上，那道题就不能再当对照。"""
    _publish(question_ids=["q5"])
    _rounds()
    assert _change(_one())["conclusion"]["status"] == "no_data"
    col("publish_records").update_one({}, {"$set": {"question_ids": ["q1", "q3"]}})
    got = published("formal", product_id=PID)
    c = _change(got["records"][0])
    assert c["control"] is None and c["conclusion"]["status"] == "no_control" and c["base"]["n"] == 20
    assert [q["question_id"] for q in got["spent_controls"]] == ["q3"]


def test_typed_and_automatic_rounds_are_flagged():
    _publish()
    _rounds()
    col("eval_snapshots").update_many({"collect_round": 1}, {"$set": {"collect_method": "playwright_c_web"}})
    assert "人工录入" in _change(_one())["source_note"]


def test_overall_puts_all_written_questions_together():
    """第二篇是第 2 轮问完以后才发的，它的问题不能算进第 2 轮的效果里。"""
    _publish()
    _publish("late", "https://b.example/2", "q2", AFTER + timedelta(days=1))
    _rounds()
    [c] = published("formal", product_id=PID)["overall"]
    assert (c["platform"], c["question_ids"], c["base"]["n"], c["conclusion"]["status"]) == (DB, ["q1"], 10, "changed")
    _ask("q1", 3, AFTER + timedelta(days=2), 10, 10)
    _ask("q2", 3, AFTER + timedelta(days=2), 0, 10)
    _ask("q3", 3, AFTER + timedelta(days=2), 2, 10)
    [c] = published("formal", product_id=PID)["overall"]
    assert (c["question_ids"], c["cur"]["round"], c["cur"]["k"], c["cur"]["n"]) == (["q1", "q2"], 3, 10, 20)


@pytest.mark.parametrize("ids", [[], ["gone"], ["q5"]], ids=["不对应任何问题", "问题删了", "只有含品牌名的问题"])
def test_an_old_article_without_usable_questions_does_not_move_the_start(ids):
    """一个能比的问题都没有的旧内容，不能决定拿哪一轮当前一轮。"""
    col("questions").insert_one({"question_id": "gone", "text": "删掉的", "question_set_version": "formal", "product_id": PID, "deleted_at": OUT})
    _publish()
    _rounds()
    _publish("old", "https://b.example/0", at=OUT - timedelta(days=30), question_ids=ids)
    [c] = published("formal", product_id=PID)["overall"]
    assert (c["conclusion"]["status"], c["base"]["round"], c["cur"]["round"]) == ("changed", 1, 2)


def test_only_articles_without_questions():
    _publish(question_ids=[])
    _rounds()
    [c] = published("formal", product_id=PID)["overall"]
    assert c["conclusion"]["status"] == "no_question"


# ---- 接口 ----

@pytest.fixture
def api():
    with TestClient(app) as c:
        def login(name, role, products=(PID,)):
            col("users").insert_one({"user_id": name, "username": name, "password_hash": hash_password("pw"), "role": role, "products": list(products)})
            return {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": name, "password": "pw"}).json()["token"]}
        c.login = login
        yield c


def test_questions_can_be_picked_by_hand(api):
    _publish()
    _publish("ys", product_id="p-ys")
    h = api.login("op", "operator")

    def put(rid, ids, who=h):
        return api.put(f"/api/retest/published/{rid}/questions", json={"question_ids": ids}, headers=who)
    assert put("pub1", ["q2", "q1", "q2"]).json() == {"question_ids": ["q2", "q1"]}
    got = api.get("/api/retest/published", params={"product_id": PID}, headers=h).json()
    assert got["records"][0]["question_ids"] == ["q2", "q1"]
    log = col("audit_logs").find_one({"action": "publish_questions_set"})
    assert log["target"] == "pub1" and log["detail"] == {"before": ["q1"], "after": ["q2", "q1"]}
    assert put("pub1", []).status_code == 200 and _one()["question_ids"] == []  # 选了「都不对应」
    assert put("pub1", ["没有这题"]).status_code == 422
    assert put("none", ["q1"]).status_code == 404
    assert put("ys", ["q1"]).status_code in (403, 404)


def test_deleted_question_does_not_lock_the_article(api):
    """对应的问题删了，页面上去不掉它；再保存时去掉，不能一直报错。"""
    _publish(question_ids=["q1", "q2"])
    col("questions").update_one({"question_id": "q1"}, {"$set": {"deleted_at": OUT}})
    h = api.login("op", "operator")

    def put(ids):
        return api.put("/api/retest/published/pub1/questions", json={"question_ids": ids}, headers=h)
    assert put(["q1", "q2", "q3"]).json() == {"question_ids": ["q2", "q3"]}
    assert _one()["question_ids"] == ["q2", "q3"]
    assert put(["q1", "q2"]).status_code == 422  # 已经去掉了，再选就是选了不存在的题


def test_only_staff_who_run_retests_can_see_it(api):
    for role in ("client", "editor", "annotator", "fact_reviewer"):
        assert api.get("/api/retest/published", params={"product_id": PID}, headers=api.login(role, role)).status_code == 403
    assert api.get("/api/retest/published", params={"product_id": PID}, headers=api.login("ys", "operator", ["p-ys"])).status_code == 403
