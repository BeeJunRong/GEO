"""报表里的「AI 说错了什么」：客户版只列人工确认过的，内部版按错误类型和平台列。全部虚构。"""
from __future__ import annotations

import re
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.facts.store import add_fact, update_fact
from geo.facts.versions import fact_marks
from geo.report import generator
from geo.report.client import generate_client_report
from geo.scoring.r4 import RULE_VERSION
from geo.verify import queue

PID, BRAND = "p-star", "星澜"
ME = {"username": "u-1"}
TITLE = "AI 说错了什么"


@pytest.fixture(autouse=True)
def product(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    col("products").insert_one({"product_id": PID, "name": BRAND, "match": {"names": [BRAND]}})
    col("questions").insert_many([{"question_id": f"q{i}", "text": f"精华怎么挑{i}", "question_set_version": "formal", "frozen": True,
                                   "contains_brand_word": False, "product_id": PID} for i in (1, 2, 3)])


@pytest.fixture
def price():
    return add_fact(BRAND, "星澜精华售价 299 元", "price", "https://example.com/price", product_id=PID)


def answer(sid, *wrong, qid="q1", platform="doubao", rnd=1, error="factual", tail="", acc="ok", fact=None):
    """存一个打过分的回答；wrong 是判为矛盾的几段原文。"""
    fact = fact or col("brand_facts").find_one({})
    text = "可以看看星澜。" + "".join(f"星澜精华{w}，**性价比不错**。" for w in wrong) + tail
    snap = {"_id": sid, "question_id": qid, "question_set_version": "formal", "platform": platform, "collect_round": rnd,
            "collect_path": "c_web" if platform == "doubao" else "official_api", "scoring_eligible": True, "is_sample": False,
            "product_id": PID, "raw_answer_full": text, "repeat_idx": 1, "collected_at": datetime(2026, 12, 20, 4), "cited_urls": []}
    items = [{"category": "价格区间", "claim": f"星澜精华{w}", "span": w, "verdict": "contradicted", "fact_id": fact["fact_id"],
              "error_type": error, "time_sensitive": True, "method": "rule", "basis": fact["fact"]} for w in wrong]
    items.append({"category": "成分", "claim": "星澜精华含烟酰胺", "span": "可以看看", "verdict": "supported", "fact_id": fact["fact_id"],
                  "error_type": None, "time_sensitive": False, "method": "rule", "basis": ""})
    n = len(wrong)
    doc = {"snapshot_id": sid, "product_id": PID, "brand_word": BRAND, "rule_version": RULE_VERSION, "acc_status": acc, "acc_items": items,
           "total_score": 0.5, "computed_at": datetime(2026, 12, 20, 5),
           "dimensions": {"mention": {"score": 1.0}, "acc": {"score": 1 / (1 + n)}}}
    col("eval_snapshots").insert_one(snap)
    queue.sync(snap, doc, [fact])
    col("scores").insert_one(doc)
    return [i["review_id"] for i in items if i.get("review_id")]


def client_page(**kw):
    r = generate_client_report("formal", "doubao", product_id=PID, **kw)
    return open(r["html_path"], encoding="utf-8").read(), r


def text(html):
    body = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


def inner(**kw):
    r = generator.generate_report("formal", "doubao", language="zh", product_id=PID, **kw)
    return text(open(r["html_path"], encoding="utf-8").read())


# ---- 客户版 ----

def test_client_sees_only_confirmed_ones(price):
    [a] = answer("s1", "售价 399 元", error="outdated")
    [b] = answer("s2", "售价 499 元", qid="q2")
    [c] = answer("s3", "售价 599 元", qid="q2")
    answer("s4", "售价 699 元", qid="q3")
    queue.decide(a, "said_wrong", ME)
    queue.decide(b, "not_wrong", ME)
    queue.decide(c, "fact_wrong", ME)
    t = text(client_page()[0])
    part = t[t.index(TITLE):]
    assert "精华怎么挑1" in part and "星澜精华售价 399 元，性价比不错。" in part    # 整句原话，去掉排版符号
    assert "星澜精华售价 299 元" in part and "说的是旧情况" in part
    assert not any(x in t for x in ("499", "599", "699"))


def test_quotes_our_sentence_not_a_rivals(price):
    """竞品那句也有「售价 399 元」，客户版和内部版引用的都得是说我们的那一句。"""
    [rid] = answer("s1", "售价 399 元")
    col("review_queue").delete_many({})
    text_ = "云杉精华的售价 399 元，偏贵。星澜精华售价 399 元，也不便宜。"
    col("eval_snapshots").update_one({"_id": "s1"}, {"$set": {"raw_answer_full": text_, "mention_spans": [{"text": BRAND, "start": text_.index(BRAND)}]}})
    doc = col("scores").find_one({"snapshot_id": "s1"})
    queue.sync(col("eval_snapshots").find_one({"_id": "s1"}), doc, [price])
    col("scores").replace_one({"_id": doc["_id"]}, doc)
    queue.decide(rid, "said_wrong", ME)
    for t in (text(client_page()[0]), inner()):
        assert "星澜精华售价 399 元，也不便宜。" in t and "云杉" not in t


def test_two_claims_in_one_answer_are_not_two_answers(price):
    """「都是 399 元」拆成两条、对的是同一条事实：还是一个回答说的。"""
    update_fact(price["fact_id"], {"fact": "星澜精华售价 299 元，星澜面霜售价 199 元"}, ME)
    fact = col("brand_facts").find_one({})
    for sid in ("s1", "s2"):
        for rid in answer(sid, "都是 399 元", fact=fact):
            queue.decide(rid, "said_wrong", ME)
        doc = col("scores").find_one({"snapshot_id": sid})
        doc["acc_items"].insert(0, {**doc["acc_items"][0], "claim": "星澜面霜都是 399 元"})
        queue.sync(col("eval_snapshots").find_one({"_id": sid}), doc, [fact])
        queue.decide(doc["acc_items"][0]["review_id"], "said_wrong", ME)
    assert len(queue.entries({"product_id": PID})) == 4 and "2 个回答这么说" in text(client_page()[0])


def test_same_mistake_is_listed_once_with_a_count(price):
    for i in range(3):
        queue.decide(answer(f"s{i}", "售价 399 元")[0], "said_wrong", ME)
    t = text(client_page()[0])
    assert t.count("售价 399 元") == 1 and "3 个回答这么说" in t


def test_reviewer_can_correct_the_error_type(price):
    queue.decide(answer("s1", "售价 399 元")[0], "said_wrong", ME, error_type="confusion")
    assert "和别的产品或品牌弄混了" in text(client_page()[0])


def test_client_cannot_tell_that_something_is_waiting(price):
    """有没有待复核的，页面、列表里的摘要都一样。"""
    answer("s1")
    clean, a = client_page()
    col("eval_snapshots").delete_many({})
    col("scores").delete_many({})
    answer("s1", tail="星澜精华售价 399 元。")
    snap = col("eval_snapshots").find_one({"_id": "s1"})
    doc = {"acc_status": "ok", "product_id": PID, "brand_word": BRAND, "acc_items": [{
        "category": "价格区间", "claim": "x", "span": "售价 399 元", "verdict": "contradicted", "fact_id": price["fact_id"],
        "error_type": "factual", "method": "rule", "basis": price["fact"]}]}
    queue.sync(snap, doc, [price])
    waiting, b = client_page()
    assert (a["unreviewed"], b["unreviewed"]) == (0, 1)
    assert clean == waiting and "没有人工确认" in text(clean)
    docs = {d["run_id"]: d for d in col("report_runs").find()}
    skip = ("_id", "run_id", "html_path", "created_at")
    one, two = ({k: v for k, v in docs[r["run_id"]].items() if k not in skip} for r in (a, b))
    assert one == two


def test_confirmed_mistake_disappears_when_the_fact_changed(price):
    queue.decide(answer("s1", "售价 399 元")[0], "said_wrong", ME)
    update_fact(price["fact_id"], {"fact": "星澜精华售价 199 元"}, ME)
    html, r = client_page()
    assert "399" not in html and "199" not in html
    assert r["unreviewed"] == 1                               # 告诉操作的人，不能悄悄少一条
    assert queue.entries({"product_id": PID})[0]["status"] == "waiting"


def test_only_this_round_and_platform(price):
    queue.decide(answer("s1", "售价 399 元", rnd=1)[0], "said_wrong", ME)
    answer("s2", rnd=2)
    answer("s3", "售价 499 元", platform="deepseek_api", rnd=2)
    html, r = client_page()
    assert "399" not in html and r["unreviewed"] == 0
    assert "399" in client_page(collect_round=1)[0]


def test_text_is_escaped(price):
    col("brand_facts").update_one({}, {"$set": {"fact": "<b>299</b> 元"}})
    fact = col("brand_facts").find_one({})
    queue.decide(answer("s1", "<i>售价 399 元", fact=fact)[0], "said_wrong", ME)
    html, _ = client_page()
    assert "<i>" not in html and "<b>299" not in html and "&lt;b&gt;299" in html


def test_no_answers_no_section():
    html, r = client_page()
    assert TITLE not in html and r["unreviewed"] == 0


def test_operator_is_reminded_and_client_is_not(price):
    answer("s1", "售价 399 元")
    with TestClient(app) as c:
        def login(role):
            col("users").insert_one({"user_id": role, "username": role, "password_hash": hash_password("pw"), "role": role,
                                     "products": [PID]})
            token = c.post("/api/auth/login", json={"username": role, "password": "pw"}).json()["token"]
            return {"Authorization": f"Bearer {token}"}
        op, cli = login("operator"), login("client")
        col("users").insert_one({"user_id": "adm", "username": "adm", "password_hash": hash_password("pw"), "role": "admin", "products": []})
        token = c.post("/api/auth/login", json={"username": "adm", "password": "pw"}).json()["token"]
        r = c.post(f"/api/reports/client?product_id={PID}&platform=doubao", headers=op).json()
        assert r["unreviewed"] == 1
        c.post(f"/api/reports/{r['run_id']}/review", headers={"Authorization": f"Bearer {token}"}, json={"status": "approved"})
        got = c.get(f"/api/reports?product_id={PID}", headers=cli)
        assert len(got.json()) == 1 and "unreviewed" not in got.text and "review" not in got.text
        for path in ("/api/verify", "/api/verify?status=done", f"/api/export/raw?product_id={PID}&version=formal&platform=doubao", f"/api/facts?product_id={PID}"):
            url = path if "product_id" in path else f"{path}{'&' if '?' in path else '?'}product_id={PID}"
            assert c.get(url, headers=cli).status_code == 403, path


# ---- 内部版 ----

def test_internal_counts_by_type_and_platform(price):
    ids = answer("s1", "售价 399 元", "售价 499 元") + answer("s2", "售价 599 元", error="outdated", qid="q2")
    answer("s3", "售价 699 元", platform="deepseek_api", rnd=1, qid="q3")
    answer("s4", "售价 799 元", platform="deepseek_api", rnd=4, qid="q3")   # 别的平台取它最新的一轮
    queue.decide(ids[0], "not_wrong", ME)
    queue.decide(ids[2], "said_wrong", ME)
    t = inner()
    part = t[t.index("说错的内容"):t.index("问句级明细")]
    assert "豆包（网页） 第 1 轮" in part and "第 4 轮" in part
    assert "和事实不符 1 1" in part and "说的是旧情况 1 0" in part
    assert "还没有人工复核 1 1" in part and "人工判为没说错（不算在上面） 1 0" in part and "是事实库该改（不算在上面） 0 0" in part
    assert "星澜精华售价 499 元" in part and "售价 799 元" in part and "售价 699 元" not in part and "售价 399 元" not in part
    # 人工判为没说错的，明细和准确率里也不算矛盾
    assert "支持2/反驳2/未核实0" in t


def test_internal_human_error_type_wins(price):
    queue.decide(answer("s1", "售价 399 元")[0], "said_wrong", ME, error_type="confusion")
    t = inner()
    assert "和别的产品或品牌弄混了 1" in t and "和事实不符 1" not in t


def test_internal_not_measured_is_not_zero(price):
    answer("s1", "售价 399 元")
    answer("s2", platform="deepseek_api", acc="unavailable")
    assert "和事实不符 1 没测到" in inner()


def test_internal_survives_a_platform_no_longer_used(price):
    """库里留着已经不用的平台代号，别的平台的报表照样出。"""
    answer("s1", "售价 399 元")
    answer("s2", "售价 499 元", platform="retired", qid="q2")
    t = inner()
    assert "和事实不符 1" in t and "售价 499 元" not in t


def test_internal_nothing_wrong(price):
    answer("s1")
    assert "没有判出说错的内容" in inner()


def test_internal_says_when_wording_was_not_checked(price):
    """文字类说法没有交给模型对照资料：要写明没有核对，不能让人以为查过、没有错。"""
    answer("s1")
    answer("s2", qid="q2")
    assert "文字类说法没有核对" not in inner()
    col("scores").update_one({"snapshot_id": "s1"}, {"$set": {"claim_llm": "off"}})
    col("scores").update_one({"snapshot_id": "s2"}, {"$set": {"claim_llm": "on"}})
    t = inner()
    assert "第 1 轮：文字类说法没有核对（1 条回答）" in t and "没有判出说错的内容。" not in t.replace("规则能判的说法里没有判出说错的内容。", "")
    answer("s3", "售价 399 元", qid="q3")
    t = inner()
    assert "和事实不符 1" in t and "文字类说法没有核对（1 条回答）" in t
    en = generator.generate_report("formal", "doubao", language="en", product_id=PID)
    assert "wording was not checked" in text(open(en["html_path"], encoding="utf-8").read())


def test_internal_unchecked_note_skips_answers_with_nothing_to_check(price):
    """没提到品牌的没有说法可核对；没测到的已经另外写了。"""
    answer("s1")
    answer("s2", qid="q2", acc="unavailable")
    answer("s3", qid="q3")
    col("scores").update_many({"snapshot_id": {"$ne": "s1"}}, {"$set": {"claim_llm": "off"}})
    col("scores").update_one({"snapshot_id": "s3"}, {"$set": {"dimensions.mention.score": 0.0, "acc_items": []}})
    assert "文字类说法没有核对" not in inner()


def test_marks_match_what_the_queue_stores(price):
    answer("s1", "售价 399 元")
    assert col("review_queue").find_one({})["fact_mark"] == fact_marks([price])[price["fact_id"]]
