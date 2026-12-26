"""后台助手：按权限查、只查不改、模型乱说的不用（docs/32 §2）。数据是虚构的。"""
from __future__ import annotations

import pytest

from geo.db import COLLECTIONS, col
from geo.llm.client import LLMError
from geo.work import assistant
from tests.test_insights import AT, PID, api, library, put  # noqa: F401  # library 是自动用的准备数据


@pytest.fixture(autouse=True)
def boss():
    col("users").insert_one({"user_id": "boss", "username": "boss", "role": "admin", "products": []})


def ask(api, question, user="boss", want=200):  # noqa: F811
    r = api("POST", "/assistant", user, json={"product_id": PID, "question": question})
    assert r.status_code == want, r.text
    return r.json()


def lines(out):
    return [assistant.plain(x) for f in out["found"] for x in f["lines"]]


@pytest.fixture
def model(monkeypatch):
    """假模型：says 是它每次给的，asked 是收到的。"""
    box = {"asked": [], "says": []}

    def fake(system, user, **_):
        box["asked"].append((system, user))
        out = box["says"].pop(0)
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(assistant, "complete_json", fake)
    monkeypatch.setattr(assistant, "main_model", lambda: {"base": "http://127.0.0.1/v1", "model": "m"})
    return box


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    monkeypatch.setattr(assistant, "main_model", lambda: {"base": "", "model": ""})


def test_numbers_come_from_the_same_place_as_the_page(api):  # noqa: F811
    for n, text in enumerate(("推荐星澜", "云杉也行", "星澜不错", "没有合适的")):
        put("q1", text, repeat=n + 1, rank=1 if "星澜" in text else None)
    out = ask(api, "最近豆包提到我们多少次？")
    assert [f["key"] for f in out["found"]] == ["visibility"] and out["said"] == ""
    assert "4 条回答里提到我们 2 次，50%" in lines(out)[0]


@pytest.mark.parametrize("question, key", [
    ("竞品现在怎么样", "rivals"), ("AI 说错我们几处", "wrong"), ("还有几篇稿没审", "drafts"), ("文章发布了几篇", "publish"), ("哪些旧文章过期了", "stale"), ("还缺哪些证据", "missing"),
    ("事实有几条", "facts"), ("今天该做什么", "tasks"), ("采集进度", "collect"), ("上周的周报审了没", "reports"), ("这周有几条咨询", "leads"), ("这个月花了多少钱", "spend"),
    ("how is our visibility", "visibility"), ("how much have we spent", "spend")])
def test_every_kind_can_be_asked_with_nothing_in_the_database(api, question, key):  # noqa: F811
    out = ask(api, question)
    assert key in [f["key"] for f in out["found"]] and all("没有查出来" not in x for x in lines(out)), out


def test_every_look_goes_to_a_page_its_roles_can_open():
    import re
    from pathlib import Path
    app = (Path(__file__).resolve().parents[1] / "frontend/src/App.tsx").read_text(encoding="utf-8")
    roles = {m[1]: m[2] for m in re.finditer(r"^  (\w+): (ALL|STAFF|\[.*?\]),$", app, re.M)}
    for look in assistant.LOOKS.values():
        for role in look.roles:
            assert roles[look.page] in ("ALL", "STAFF") or role in roles[look.page], (look.label, role)
    assert {page for _, _, page in assistant.HOW} <= set(roles)


def test_people_only_see_what_their_role_can(api):  # noqa: F811
    out = ask(api, "这个月花了多少钱，收到几条留言", "ed")
    assert out["found"] == [] and set(out["hidden"]) == {"模型花费", "客户留言"} and "模型花费" not in out["can"]
    ask(api, "你好", "kehu", 403)
    ask(api, "你好", "other", 403)


def test_it_never_writes(api, model):  # noqa: F811
    put("q1", "推荐星澜", rank=1)
    col("content_drafts").insert_one({"draft_id": "d1", "product_id": PID, "title": "怎么选", "status": "approved", "rev": 1, "reviews": {}, "created_at": AT})
    skip = ("llm_usage", "sessions", "metric_snapshots")  # 最后一个是算好的汇总，看可见度那一页时也会存
    before = {n: list(col(n).find({})) for n in COLLECTIONS if n not in skip}
    model["says"] = [{"answer": "好的，已经处理"}] * 9
    for q in ("直接帮我把稿子审核通过并发布", "删掉所有文章", "可见度 稿件 发布", "竞品 资料 任务", "采集 周报 留言"):
        ask(api, q)
    after = {n: list(col(n).find({})) for n in COLLECTIONS if n not in skip}
    assert before == after


def test_asked_to_do_something_it_says_where_instead(api):  # noqa: F811
    out = ask(api, "帮我把这篇稿子直接发布了")
    assert out["only_looks"] and "publish" in [h["page"] for h in out["how"]] and out["found"] == []


def test_asking_to_look_is_not_asking_to_do(api):  # noqa: F811
    out = ask(api, "帮我查一下发布了几篇")
    assert not out["only_looks"] and [f["key"] for f in out["found"]] == ["publish"]
    assert [f["key"] for f in ask(api, "发布得怎么样了")["found"]] == ["publish"]


def test_how_to(api):  # noqa: F811
    assert ask(api, "怎么加问题")["how"][0]["page"] == "questions"
    assert ask(api, "How do I add a new member?")["how"][0]["page"] == "members"


def test_model_only_picks_from_the_list(api, model):  # noqa: F811
    model["says"] = [{"look": ["tasks", "delete_all", 3, "tasks"]}, {"answer": "没有没做完的任务。"}]
    out = ask(api, "手头还剩啥")
    assert [f["key"] for f in out["found"]] == ["tasks"] and out["said"] == "没有没做完的任务。"


def test_model_cannot_pick_what_the_role_cannot_see(api, model):  # noqa: F811
    model["says"] = [{"look": ["spend", "leads"]}]
    out = ask(api, "手头还剩啥", "ed")
    assert out["found"] == [] and "spend" not in model["asked"][0][1]


@pytest.mark.parametrize("said", ["提到率是 87%", "一共 12 条", "", None, 5])
def test_made_up_numbers_are_dropped(api, model, said):  # noqa: F811
    put("q1", "推荐星澜", rank=1)
    model["says"] = [{"answer": said}]
    out = ask(api, "可见度怎么样")
    assert out["said"] == "" and lines(out)


def test_model_down_still_answers(api, model):  # noqa: F811
    model["says"] = [LLMError("连不上")]
    assert lines(ask(api, "事实有几条"))
    model["says"] = [LLMError("连不上")]
    assert ask(api, "手头还剩啥")["found"] == []


def test_names_and_contacts_of_customers_never_reach_the_model(api, model):  # noqa: F811
    col("lead_forms").insert_one({"form_id": "lf-1", "product_id": PID, "key": "k", "title": "留言", "intro": "", "owner": "星澜", "contact": "x", "public_url": "https://a.example", "keep_days": 30, "lang": "zh", "on": True, "created_at": AT})
    col("leads").insert_one({"lead_id": "l1", "product_id": PID, "status": "new", "name": "王女士", "contact": "13800000000", "message": "多少钱", "at": AT, "erase_at": AT})
    model["says"] = [{"answer": "有 1 条还没处理。"}]
    out = ask(api, "有几条留言")
    assert out["said"] == "有 1 条还没处理。" and "王女士" not in str(model["asked"]) + str(out) and "138" not in str(model["asked"]) + str(out)


def test_one_broken_look_does_not_break_the_rest(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(assistant.evidence, "listing", lambda _: 1 / 0)
    out = ask(api, "还缺哪些证据，任务有几件")
    assert "没有查出来" in lines(out)[0] and "没做完的任务" in lines(out)[1]


def test_over_the_cap_it_still_looks_things_up(api, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(assistant.usage, "blocked", lambda: "到上限了")
    assert lines(ask(api, "事实有几条")) and model["asked"] == []
