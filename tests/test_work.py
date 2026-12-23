"""任务和排期、选题矩阵、资料清单、品牌口气、检查别人的稿、开局引导。品牌和数据都是虚构的。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.content import evidence, generator, verifier, writer
from geo.content.voice import voice_of
from geo.db import col
from geo.publish import sender, tasks as publishing
from tests.test_insights import PID, library, put  # noqa: F401  # library 是自动用的准备数据

AT = datetime(2026, 12, 20, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def more():
    for name, role in (("sh", "fact_reviewer"), ("bz", "annotator")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "password_hash": hash_password("pw"), "products": [PID]})


@pytest.fixture
def api():
    with TestClient(app) as c:
        def call(method, path, user="op", **kw):
            token = sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def fact(text, confirmed=True, **more):
    fid = f"f{col('brand_facts').count_documents({})}"
    col("brand_facts").insert_one({"product_id": PID, "fact_id": fid, "entity": "星澜", "fact": text, "fact_type": "claim", "source_url": "https://example.com/a",
                                   "confirmed": confirmed, "created_at": AT, "collected_at": AT, **more})
    return fid


def new(api, user="op", **more):
    return api("POST", "/tasks", user, json={"product_id": PID, "title": "写一篇", "kind": "write", **more})


# ---- 任务 ----

def test_task_is_not_created_twice_for_the_same_question(api):
    a = new(api, question_id="q1", assignee="ed", due="2027-01-05").json()
    b = new(api, question_id="q1").json()
    assert b["task_id"] == a["task_id"] and b["reused"]
    api("PUT", f"/tasks/{a['task_id']}", json={"status": "done"})
    assert new(api, question_id="q1").json()["task_id"] != a["task_id"]


def test_task_input_is_checked(api):
    assert new(api, title=" ").status_code == 422
    assert "不能看这个品牌" in new(api, assignee="other").json()["detail"]
    assert "不能看这个品牌" in new(api, assignee="kehu").json()["detail"]
    assert new(api, question_id="没有").status_code == 422
    assert new(api, due="2027-13-01").status_code == 422
    assert new(api, "other").status_code == 403 and new(api, "kehu").status_code == 403 and new(api, "bz").status_code == 403


def test_only_managers_can_hand_out_work(api):
    t = new(api, assignee="sh").json()["task_id"]
    assert api("PUT", f"/tasks/{t}", "sh", json={"status": "doing"}).json()["status"] == "doing"
    assert api("PUT", f"/tasks/{t}", "sh", json={"due": "2027-01-01"}).status_code == 403
    assert api("PUT", f"/tasks/{t}", "bz", json={"status": "done"}).status_code == 403
    free = new(api, title="没人做").json()["task_id"]
    assert api("PUT", f"/tasks/{free}", "bz", json={"assignee": "sh"}).status_code == 403
    assert api("PUT", f"/tasks/{free}", "bz", json={"assignee": "bz"}).json()["assignee"] == "bz"
    assert api("PUT", f"/tasks/{t}", "other", json={"status": "done"}).status_code == 403
    assert api("PUT", f"/tasks/{t}", json={"title": None}).status_code == 422
    assert api("PUT", f"/tasks/{t}", json={"assignee": None}).json()["assignee"] is None  # 安排任务的人能收回来


def test_board_puts_the_most_urgent_first(api):
    for title, due in (("没定", None), ("晚", "2027-02-01"), ("早", "2027-01-01")):
        new(api, title=title, due=due)
    b = api("GET", f"/tasks?product_id={PID}", "bz").json()
    assert [t["title"] for t in b["tasks"]] == ["早", "晚", "没定"]
    assert "kehu" not in [p["username"] for p in b["people"]] and "other" not in [p["username"] for p in b["people"]]
    assert api("GET", f"/tasks?product_id={PID}", "kehu").status_code == 403


# ---- 定日子发 ----

def test_scheduled_post_waits_for_its_day():
    today = datetime.now(publishing.BEIJING).date()
    assert publishing.not_today({"not_before": (today + timedelta(days=1)).isoformat()})
    assert not publishing.not_today({"not_before": today.isoformat()}) and not publishing.not_today({})
    t = {"task_id": "pt1", "product_id": PID, "account_id": "ca1", "platform": "wechat", "status": "waiting", "attempt": 0,
         "not_before": (today + timedelta(days=1)).isoformat(), "content": {"title": "x"}}
    col("publish_tasks").insert_one(dict(t))
    assert sender._send(t, "w") is False and col("publish_tasks").find_one({})["status"] == "waiting"


# ---- 选题矩阵 ----

def test_matrix_shows_what_each_question_still_needs(api):
    put("q1", "云杉不错"); put("q2", "推荐星澜", rank=1, category="first"); put("q3", "星澜很好", rank=1, category="first")
    evidence.add(PID, "星澜", "水箱容量", source="draft", gap={"question_id": "q1"})
    ok = {"ok": True, "by": "a", "at": AT, "note": ""}
    base = {"product_id": PID, "rev": 1, "created_at": AT}
    col("content_drafts").insert_many([
        {**base, "draft_id": "d1", "question_id": "q1", "format": "qa", "status": "failed"},
        {**base, "draft_id": "d2", "question_id": "q1", "format": "qa", "status": "queued"},
        {**base, "draft_id": "d3", "question_id": "q2", "format": "compare", "status": "approved", "reviews": {}},
        {**base, "draft_id": "d4", "question_id": "q2", "format": "qa", "status": "approved", "reviews": {"editor": ok, "fact": {**ok, "by": "b"}}}])
    col("publish_records").insert_one({"product_id": PID, "record_id": "r1", "draft_id": "d4", "question_id": "q2"})
    new(api, question_id="q1", assignee="ed")
    m = api("GET", f"/topics?product_id={PID}", "ed").json()
    rows = {r["question_id"]: r for r in m["rows"]}
    assert [r["question_id"] for r in m["rows"]] == ["q1", "q2", "q3"]  # 没提到的在前，带品牌名的在最后
    assert rows["q1"]["drafts"]["qa"] == {"draft_id": "d2", "state": "writing"} and rows["q1"]["lacks"] == 1 and rows["q1"]["task"]["assignee"] == "ed"
    assert rows["q2"]["drafts"]["compare"]["state"] == "review" and rows["q2"]["drafts"]["qa"]["state"] == "out" and rows["q2"]["published"] == 1
    assert rows["q1"]["hits"]["doubao"] == [0, 1] and not rows["q3"]["hits"]
    assert api("GET", f"/topics?product_id={PID}", "kehu").status_code == 403


def test_question_without_a_gap_can_be_written(api):
    fact("星澜咖啡机水箱容量 1.5 升")
    r = generator.queue_draft(None, "qa", "", product_id=PID, question_id="q1")
    assert r["status"] == "queued" and col("content_drafts").find_one({})["question_text"] == "咖啡机怎么挑"
    with pytest.raises(ValueError):
        generator.queue_draft(None, "qa", "", product_id="p-b", question_id="q1")


# ---- 资料清单 ----

def test_checklist_asks_only_for_what_is_missing(api):
    fact("星澜 S1 官方价 399 元"); fact("星澜整机保修 2 年", confirmed=False)
    rows = {r["key"]: r for r in api("GET", f"/content/checklist?product_id={PID}").json()["rows"]}
    assert rows["price"]["state"] == "have" and "399" in rows["price"]["example"]
    assert rows["warranty"]["state"] == "wait" and rows["material"]["state"] == "none"
    assert api("POST", f"/content/checklist?product_id={PID}", json={"keys": ["price", "material", "没有的"]}).json()["added"] == 1
    [g] = evidence.listing(PID)
    assert g["need"].startswith("材质") and g["count"] == 0 and g["questions"] == [] and g["state"] == "todo"
    fact("外壳是 304 不锈钢", evidence_key=g["key"], created_at=datetime.now(timezone.utc) + timedelta(minutes=1))
    assert evidence.listing(PID) == []  # 补上了就不再催


# ---- 口气 ----

def test_voice_reaches_the_writer_and_the_checker(api):
    assert api("PUT", f"/products/{PID}/voice", "ed", json={"style": "像邻居聊天", "avoid": ["神器", "神器", " "]}).json() == {"style": "像邻居聊天", "avoid": ["神器"]}
    assert api("PUT", f"/products/{PID}/voice", json={"avoid": ["长" * 21]}).status_code == 422
    assert api("PUT", f"/products/{PID}/voice", "sh", json={}).status_code == 403
    b = writer.Brief("怎么挑", "星澜", "", "qa", "", [{"fact_id": "f0", "fact": "水箱 1.5 升"}], **voice_of(PID))
    said = writer._material(b, {"reader": "", "answer": "", "choose": [], "points": [], "fact_ids": ["f0"]})
    assert "像邻居聊天" in said and "神器" in said
    ok, why = verifier.verify_draft({"title": "厨房神器"}, [], avoid=["神器"])
    assert not ok and "神器" in why[0]
    plain = writer._material(writer.Brief("怎么挑", "星澜", "", "qa", "", []), {"reader": "", "answer": "", "choose": [], "points": [], "fact_ids": []})
    assert "口气" not in plain.split(writer.RULES)[1]


# ---- 别人写的稿 ----

def test_outside_article_is_compared_with_our_facts(api):
    fact("星澜 S1 官方价 399 元")
    r = api("POST", "/content/check", "sh", json={"product_id": PID, "title": "咖啡机推荐", "text": "星澜 S1 官方价 499 元。它是行业第一。"}).json()
    assert r["wrong"] == [{"said": "星澜 S1 官方价 499 元", "fact": "星澜 S1 官方价 399 元"}]
    assert any("第一" in p for p in r["problems"]) and r["mentions"] == 1 and r["facts"] == 1
    assert api("POST", "/content/check", "bz", json={"product_id": PID, "text": "x"}).status_code == 403


# ---- 开局 ----

def test_setup_follows_the_data(api):
    done = lambda: {s["key"]: s["done"] for s in api("GET", f"/setup?product_id={PID}").json()["steps"]}  # noqa: E731
    assert done() == {"brand": False, "facts": False, "questions": True, "rivals": False, "collect": False, "report": False}
    put("q1", "云杉")
    for i in range(10):
        fact(f"事实 {i}")
    assert done()["collect"] and done()["facts"]
