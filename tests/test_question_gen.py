"""AI 出题、批量加题、改层（docs/18）。模型换成假的，品牌和数据全部虚构。"""
from __future__ import annotations

import re
from itertools import cycle
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.facts.store import add_fact
from geo.jobs import store
from geo.llm.client import LLMError
from geo.questions import ai_gen
from geo.questions.rules import LAYERS, guess_layer, make_scope, problem

PID = "p-hl"
GOOD = [("扫地机器人都有哪些种类", "A"), ("家里两只猫掉毛买什么扫地机器人", "B"), ("两千块左右的扫地机器人买哪款", "C"),
        ("扫地机器人和扫拖一体机哪个更实用", "D"), ("扫地机器人一般能用几年容易坏吗", "E"),
        ("扫地机器人吸力越大扫得越干净吗", "F"), ("呼噜蓝扫地机器人晚上开着吵不吵", "G"),
        ("第一次买扫地机器人怎么挑", "A"), ("租房住小户型用哪款扫地机器人", "B"), ("扫地机器人哪个牌子好用", "C")]


class FakeModel:
    """按顺序给出每次的回答，记下收到的话。要是多问了一次，就报错。"""

    def __init__(self, *replies):
        self.replies, self.asked, self.waits = list(replies), [], []

    def __call__(self, system, user, timeout):
        self.waits.append(timeout)
        self.asked.append(system + "\n" + user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, dict) else {"questions": [{"text": t, "intent_layer": k} for t, k in reply]}


@pytest.fixture
def ask(monkeypatch):
    col("products").insert_one({"product_id": PID, "name": "呼噜蓝", "category": "扫地机器人",
                                "match": {"names": ["呼噜蓝"], "aliases": ["HULUBLUE"], "exclude": []}})

    def run(*replies, **kw):
        model = FakeModel(*replies)
        monkeypatch.setattr(ai_gen, "complete_json", model)
        return ai_gen.generate(product_id=PID, **kw), model
    return run


def _library() -> dict[str, str | None]:
    return {q["text"]: q["intent_layer"] for q in col("questions").find({"product_id": PID})}


# ---- 告诉模型什么 ----

@pytest.mark.parametrize("category", ["其他", "", None])
def test_no_category_means_no_questions(ask, category):
    col("products").update_one({"product_id": PID}, {"$set": {"category": category}})
    with pytest.raises(ai_gen.NoCategory, match="品类"):
        ask()
    assert not _library()


def test_model_is_told_the_category_facts_and_rules(ask):
    add_fact("呼噜蓝", "呼噜蓝 S3 扫地机器人的吸力为 6000Pa", "spec", "https://example.com/a", product_id=PID)
    unsure = add_fact("呼噜蓝", "呼噜蓝 S3 扫地机器人能爬楼梯", "claim", "https://example.com/a", product_id=PID)
    col("brand_facts").update_one({"fact_id": unsure["fact_id"]}, {"$set": {"confirmed": False}})
    add_fact("云杉", "云杉咖啡机的水箱容量为 2 升", "spec", "https://example.com/b", product_id="p-other")
    _, model = ask(GOOD, count=10, audience="养宠物的年轻人", scene="小户型", competitor="云帚")
    [told] = model.asked
    for words in ("扫地机器人", "吸力为 6000Pa", "养宠物的年轻人", "小户型", "云帚", "10 到 25 个字", "HULUBLUE"):
        assert words in told
    for name, what, how in LAYERS.values():
        assert name in told and what in told and how in told
    assert "爬楼梯" not in told and "咖啡机" not in told  # 没确认的、别的品牌的


def test_only_a_few_facts_are_sent_and_every_product_gets_one(ask):
    for i in range(30):
        add_fact("呼噜蓝", f"呼噜蓝 S3 扫地机器人的第 {i} 项指标为 {i} 分", "spec", "https://example.com/a", product_id=PID)
    add_fact("呼噜蓝", "呼噜蓝 T7 扫地机器人的续航时间为 180 分钟", "spec", "https://example.com/a", product_id=PID)
    _, model = ask(GOOD, count=10)
    sent = [line for line in model.asked[0].splitlines() if line.startswith("- 呼噜蓝")]
    assert len(sent) == ai_gen.MAX_FACTS and any("T7" in x for x in sent)


# ---- 逐题检查，不够再要一次 ----

def test_all_good_needs_one_call(ask):
    res, model = ask(GOOD, count=10)
    assert len(model.asked) == 1
    assert (res["asked"], res["added"], res["missing"], res["rejected"], res["not_given"]) == (10, 10, 0, [], 0)
    assert _library() == dict(GOOD)
    assert res["brand_ratio"] == 0.1 and res["warnings"] == []


def test_bad_ones_are_kept_out_and_asked_for_once_more(ask):
    first = [*GOOD[:8], ("这类产品通常有哪些核心功能", "B"), ("同类产品之间主要差异是什么", "C")]
    res, model = ask(first, GOOD[8:], count=10)
    assert (res["added"], res["missing"], len(model.asked)) == (10, 0, 2)
    assert set(_library()) == {t for t, _ in GOOD}
    assert [r["text"] for r in res["rejected"]] == ["这类产品通常有哪些核心功能", "同类产品之间主要差异是什么"]
    again = model.asked[1]
    assert "这类产品通常有哪些核心功能" in again and res["rejected"][0]["reason"] in again
    assert "B 1 题" in again and "C 1 题" in again and "A " not in again.split("这次要")[1].split("\n")[0]  # 只补缺的
    assert "家里两只猫掉毛买什么扫地机器人" in again  # 刚收下的也算已有的


def test_never_more_than_two_calls_and_says_how_many_are_missing(ask):
    res, model = ask([*GOOD[:6], ("该产品适合什么人用呢", "A")], [("最近买扫地机器人哪款好", "C")], count=10)
    assert len(model.asked) == 2 and not model.replies
    assert (res["asked"], res["added"], res["missing"]) == (10, 6, 4)
    assert len(res["rejected"]) == 2 and res["not_given"] == 3 + 3  # 第一次要 10 给 7，第二次要 4 给 1
    assert len(_library()) == 6


def test_second_failure_keeps_the_first_batch_and_says_so(ask):
    res, _ = ask(GOOD[:7], LLMError("超时了"), count=10)
    assert (res["added"], res["missing"]) == (7, 3)
    assert any("第二次" in w and "超时了" in w for w in res["warnings"])


@pytest.mark.parametrize("reply", [LLMError("连不上"), {"questions": "写好了"}, {}, {"questions": []}, {"questions": ["扫地机器人怎么挑才好"]}])
def test_first_failure_adds_nothing_and_raises(ask, reply):
    with pytest.raises(LLMError):
        ask(reply, count=10)
    assert not _library()


def test_nothing_passes_is_reported_as_zero(ask):
    bad = [("这类产品怎么样才算好用呢", "A")]
    res, _ = ask(bad, bad, count=1)
    assert (res["added"], res["missing"], len(res["rejected"])) == (0, 1, 2) and not _library()


def test_same_as_the_library_is_not_added_twice(ask):
    col("questions").insert_one({"question_id": "q0", "text": "家里三只猫掉毛买什么扫地机器人", "question_set_version": "formal",
                                 "frozen": True, "product_id": PID, "intent_layer": "B"})
    res, model = ask(GOOD, [("家里铺了地毯用什么扫地机器人", "B")], count=10)
    assert res["rejected"] == [{"text": "家里两只猫掉毛买什么扫地机器人", "reason": "和已有的「家里三只猫掉毛买什么扫地机器人」太像"}]
    assert res["added"] == 10 and "家里三只猫掉毛买什么扫地机器人" in model.asked[0]


# ---- 层 ----

def test_wrong_layer_is_corrected_or_kept_out(ask):
    res, _ = ask([("HULUBLUE 扫地机器人售后好不好", "A"),      # 带品牌名，只能是 G
                  ("扫地机器人是不是智商税", "A"),              # 规则认得出是核验
                  ("扫地机器人的水箱多久洗一次", "F"),          # 规则拿不准，听模型的
                  ("扫地机器人的抹布多久换一次", "G"),          # 没有品牌名，规则也分不出
                  ("扫地机器人的充电座放哪里合适", "Z")], [], count=5)
    assert _library() == {"HULUBLUE 扫地机器人售后好不好": "G", "扫地机器人是不是智商税": "F", "扫地机器人的水箱多久洗一次": "F"}
    assert ["层" in r["reason"] for r in res["rejected"]] == [True, True]


def test_model_layer_is_kept_when_the_question_describes_a_situation(ask):
    """真模型标对的 B，曾被规则改成 A 或 C。"""
    res, _ = ask([("小区没电梯买扫地机器人怎么选", "B"), ("地面坑坑洼洼买扫地机器人怎么选", "B"), ("买扫地机器人最该看重的是什么", "A")], count=3)
    assert _library() == {"小区没电梯买扫地机器人怎么选": "B", "地面坑坑洼洼买扫地机器人怎么选": "B", "买扫地机器人最该看重的是什么": "A"}


def test_rivals_typed_with_a_space_are_kept_out(ask):
    res, _ = ask([("云帚和净小七的扫地机器人哪个好", "D"), ("云帚的扫地机器人售后靠谱不", "E")], [], count=2, competitor="云帚 净小七")
    assert not _library() and all("竞品名" in r["reason"] for r in res["rejected"])


@pytest.mark.parametrize("category", ["扫地机器人 扫地机", "扫地机器人（扫地机）"])
def test_category_typed_another_way_still_works(ask, category):
    col("products").update_one({"product_id": PID}, {"$set": {"category": category}})
    assert ask([("扫地机器人都有哪些种类", "A"), ("家里养猫买什么扫地机好", "B")], count=2)[0]["added"] == 2


def test_brand_questions_stay_under_a_fifth(ask):
    ours = [(f"呼噜蓝扫地机器人{x}", "G") for x in ("晚上开着吵不吵", "售后电话好打吗", "能不能自己倒垃圾", "过门槛会不会卡住")]
    res, _ = ask([*GOOD[:6], *ours], [], count=10)
    assert sum("呼噜蓝" in t for t in _library()) == 2
    assert [r["reason"] for r in res["rejected"]] == ["带品牌名的题够了，最多占两成"] * 2


def test_question_mark_is_dropped(ask):
    ask([("家里两只猫掉毛买什么扫地机器人？", "B")], count=1)
    assert list(_library()) == ["家里两只猫掉毛买什么扫地机器人"]


# ---- 接口 ----

@pytest.fixture
def api():
    for name, role, products in (("op", "operator", [PID]), ("ed", "editor", [PID]), ("other", "operator", ["p-other"])):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": products, "password_hash": hash_password("pw")})
    with TestClient(app) as c:
        def call(method, path, user="op", **body):
            t = c.post("/api/auth/login", json={"username": user, "password": "pw"}).json()["token"]
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {t}"}, json={"product_id": PID, **body})
        yield call


def test_page_is_told_to_fill_the_category_first(ask, api, monkeypatch):
    col("products").update_one({"product_id": PID}, {"$set": {"category": "其他"}})
    monkeypatch.setattr(ai_gen, "complete_json", FakeModel())
    r = api("POST", "/questions/generate")
    assert r.status_code == 422 and "品类" in r.json()["detail"] and "呼噜蓝" in r.json()["detail"]


def test_page_gets_the_shortfall_and_reasons(ask, api, monkeypatch):
    model = FakeModel([*GOOD[:9], ("这类产品通常有哪些核心功能", "C")], [])
    monkeypatch.setattr(ai_gen, "complete_json", model)
    body = api("POST", "/questions/generate", brand="呼噜蓝", count=10, audience="上班族", scene="出租屋").json()
    assert (body["asked"], body["added"], body["missing"]) == (10, 9, 1)
    assert body["rejected"][0]["reason"] == "「这类产品」看不出指的是什么"
    assert "上班族" in model.asked[0] and "出租屋" in model.asked[0]
    log = col("audit_logs").find_one({"action": "generate_questions"})
    assert log["detail"] == {"asked": 10, "added": 9, "missing": 1, "skipped": 1}


@pytest.mark.parametrize("count", [0, -1, 31])
def test_count_has_limits(ask, api, count):
    assert api("POST", "/questions/generate", count=count).status_code == 422


# ---- 批量加题 ----

def test_batch_is_sorted_by_rule_and_unsure_is_left_empty(ask):
    res = ai_gen.batch_add(items=["两千块左右的扫地机器人买哪款", "扫地机器人的水箱多久洗一次", "呼噜蓝怎么样", "扫地机器人是不是智商税"], product_id=PID)
    assert res == {"version": "candidate", "added": 4, "skipped": 0, "unsorted": 1, "flagged": 1}  # 「呼噜蓝怎么样」太短，要人看一眼
    assert _library() == {"两千块左右的扫地机器人买哪款": "C", "扫地机器人的水箱多久洗一次": None, "呼噜蓝怎么样": "G", "扫地机器人是不是智商税": "F"}


def test_batch_works_before_the_category_is_filled(ask):
    col("products").update_one({"product_id": PID}, {"$set": {"category": "其他"}})
    assert ai_gen.batch_add(items=["两千块左右的扫地机器人买哪款"], product_id=PID)["added"] == 1


# ---- 改层 ----

@pytest.fixture
def three(ask):
    base = {"product_id": PID, "question_set_version": "formal", "frozen": True, "status": "frozen", "intent_layer": "A"}
    col("questions").insert_many([{**base, "question_id": "q1", "text": "扫地机器人是不是智商税", "contains_brand_word": False},
                                  {**base, "question_id": "q2", "text": "呼噜蓝扫地机器人吵不吵", "contains_brand_word": True},
                                  {**base, "question_id": "q3", "text": "别家的题", "contains_brand_word": False, "product_id": "p-other"}])


def test_layer_of_a_frozen_question_can_be_changed_and_is_logged(three, api):
    before = col("questions").find_one({"question_id": "q1"})
    assert api("PUT", "/questions/q1/layer", layer="F").json() == {"question_id": "q1", "intent_layer": "F"}
    assert col("questions").find_one({"question_id": "q1"}) == {**before, "intent_layer": "F"}  # 别的都没动
    [log] = col("audit_logs").find({"action": "question_layer_changed"})
    assert (log["target"], log["actor"]["username"], log["detail"]) == ("q1", "op", {"product_id": PID, "from": "A", "to": "F"})
    assert api("PUT", "/questions/q1/layer", layer="F").status_code == 200  # 没有变，不再记
    assert col("audit_logs").count_documents({"action": "question_layer_changed"}) == 1


@pytest.mark.parametrize("qid,layer,user,status", [
    ("q1", "G", "op", 422), ("q2", "B", "op", 422), ("q1", "H", "op", 422), ("q1", None, "op", 422),
    ("q3", "B", "op", 404), ("q9", "B", "op", 404), ("q1", "B", "ed", 403), ("q1", "B", "other", 403),
])
def test_layer_change_is_refused(three, api, qid, layer, user, status):
    assert api("PUT", f"/questions/{qid}/layer", user, layer=layer).status_code == status
    assert {q["intent_layer"] for q in col("questions").find()} == {"A"}


def test_deleted_question_cannot_be_changed(three, api):
    col("questions").update_one({"question_id": "q1"}, {"$set": {"deleted_at": 1}})
    assert api("PUT", "/questions/q1/layer", layer="F").status_code == 404


def test_layer_follows_when_the_brand_words_change(three, api):
    """「小蓝」加成别名，带「小蓝」的题就是品牌题；去掉以后还原，人改过的层不能丢。每次变层都记审计。"""
    ours = {"product_id": PID, "contains_brand_word": False, "question_set_version": "formal"}
    col("questions").insert_many([{**ours, "question_id": "q4", "text": "小蓝和别的扫地机器人有什么区别", "intent_layer": "D"},
                                  {**ours, "question_id": "q5", "text": "家里养猫买小蓝扫地机器人行不行", "intent_layer": "B"},
                                  {**ours, "question_id": "q6", "text": "两千块的小蓝扫地机器人买哪款", "intent_layer": "G", "contains_brand_word": True}])
    col("users").insert_one({"user_id": "boss", "username": "boss", "role": "admin", "password_hash": hash_password("pw")})
    assert api("PUT", "/questions/q5/layer", layer="C").status_code == 200
    layers = lambda: {q["question_id"]: (q["contains_brand_word"], q["intent_layer"]) for q in col("questions").find({"product_id": PID})}  # noqa: E731
    logs = lambda: [(x["target"], x["actor"]["username"], x["detail"]["from"], x["detail"]["to"])  # noqa: E731
                    for x in col("audit_logs").find({"action": "question_layer_changed"})]
    rename = lambda aliases: api("PUT", f"/products/{PID}", "boss", match={"names": ["呼噜蓝"], "aliases": aliases, "exclude": []})  # noqa: E731

    assert rename(["小蓝"]).status_code == 200
    assert layers() == {"q1": (False, "A"), "q2": (True, "A"), "q4": (True, "G"), "q5": (True, "G"), "q6": (True, "G")}  # q2 是不是带品牌名没变，不动
    assert rename([]).status_code == 200
    assert layers() == {"q1": (False, "A"), "q2": (True, "A"), "q4": (False, "D"), "q5": (False, "C"), "q6": (False, "C")}  # q6 没有记录，按规则分
    assert sorted(logs()) == sorted([("q5", "op", "B", "C"), ("q4", "boss", "D", "G"), ("q5", "boss", "C", "G"),
                                     ("q4", "boss", "G", "D"), ("q5", "boss", "G", "C"), ("q6", "boss", "G", "C")])


def test_unsorted_questions_are_their_own_group_in_a_quick_run(ask):
    for i in range(12):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal", "frozen": True,
                                     "product_id": PID, "intent_layer": "A" if i < 6 else None})
    for _ in range(5):
        picked = store.create_draft("formal", "deepseek_api", product_id=PID, scope="quick")["questions"]
        assert sorted(int(q["question_id"][1:]) < 6 for q in picked) == [False, False, True, True]


def test_model_answers_without_thinking_first(ask, monkeypatch):
    """先思考再写 20 题，380 秒也写不完。只有出题关掉，不看 .env。"""
    asked = []
    monkeypatch.setattr("geo.llm.client.complete_json", lambda s, u, **kw: asked.append(kw) or {"questions": [{"text": t, "intent_layer": k} for t, k in GOOD]})
    assert ai_gen.generate(count=10, product_id=PID)["added"] == 10
    assert asked == [{"timeout": ai_gen.WAITS[0], "effort": "none"}]


def test_first_ask_waits_longer_and_both_fit_in_one_page_request(ask):
    """大半时间在排队，补一题也等过 150 秒以上，所以第二次也不能太短。"""
    _, model = ask([("扫地机器人都有哪些种类", "A")], [("扫地机器人分几种", "A")], count=20)
    nginx = (Path(__file__).resolve().parents[1] / "frontend/nginx.conf").read_text(encoding="utf-8")
    first, second = model.waits
    assert first >= 300 and first > second >= 200
    assert first + second < int(re.search(r"proxy_read_timeout (\d+)s", nginx)[1]) - 60


@pytest.mark.parametrize("layer", list(LAYERS))
def test_examples_shown_to_the_model_follow_our_own_rules(layer):
    """例句自己不合格，模型就会照着学错。"""
    for text, category in zip(ai_gen.EXAMPLES[layer], cycle(("洗衣机", "考勤软件"))):
        scope = make_scope(category, [], ["某某"], [])
        assert problem(text, scope, []) is None, text
        assert guess_layer(text, scope.words, layer == "G") in (layer, None), text
