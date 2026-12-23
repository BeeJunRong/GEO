"""评测集接口：盲标不漏答案、权限、重标、看详情转练习份、成绩只给总分。数据全部虚构。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.evalset.store import add_label, item_labels, resolve
from geo.facts.store import add_fact

PID = "p-xl"
P = {"product_id": PID}
ANSWER = "先看成分。\n星澜精华😀含 5% 烟酰胺。\n星澜精华😀含 5% 烟酰胺，售价 299 元。"
CLAIM = "含 5% 烟酰胺"
NO = {"mentioned": False, "recommend": None, "rank": None, "facts": []}


def _yes(facts: list | None = None, **extra) -> dict:
    return {"mentioned": True, "recommend": "recommend", "rank": 1, "facts": facts, **extra}


@pytest.fixture
def client():
    with TestClient(app) as c:
        col("products").insert_many([
            {"product_id": PID, "name": "星澜", "match": {"names": ["星澜"], "aliases": ["XINGLAN"], "exclude": ["星澜湾"]}},
            {"product_id": "p-other", "name": "云杉"}])
        yield c


def _h(client: TestClient, name: str = "anno1", role: str = "annotator", products: tuple = (PID,)) -> dict:
    col("users").delete_many({"username": name})
    col("users").insert_one({"user_id": f"u-{name}", "username": name, "role": role, "products": list(products),
                             "password_hash": hash_password("pw")})
    r = client.post("/api/auth/login", json={"username": name, "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _items(n: int = 3, **extra) -> list[dict]:
    docs = [{"item_id": f"i{k:02}", "source": "SRC-real", "split": "sealed", "group": f"q{k:02}", "case_type": "CASE-否定句",
             "question": f"第 {k} 个问题？", "answer": ANSWER, "engine": "ENGINE-A", "channel": "desktop", "date": "DATE-1",
             "model": "MODEL-1", "brand": "星澜", "brand_match": {"names": ["星澜"], "aliases": ["XINGLAN"], "exclude": ["星澜湾"]},
             "product_id": PID, "facts_version": None, **extra} for k in range(n)]
    col("gold_items").insert_many([dict(d) for d in docs])
    return docs


def _next(client, h, mode: str = "new") -> dict:
    r = client.get("/api/goldset/next", headers=h, params={**P, "mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def _save(client, h, item_id: str, answer: dict | None = NO, **extra):
    return client.post("/api/goldset/labels", headers=h, json={"item_id": item_id, "answer": answer, **extra})


def _label_all(client, h, answer: dict = NO) -> list[str]:
    seen = []
    while item := _next(client, h)["item"]:
        assert _save(client, h, item["item_id"], answer).status_code == 200
        seen.append(item["item_id"])
    return seen


def _progress(client, h) -> dict:
    return client.get("/api/goldset/progress", headers=h, params=P).json()


def _age(days: int, name: str = "anno1") -> None:
    for x in col("gold_labels").find({"labeler.name": name}):
        col("gold_labels").update_one({"_id": x["_id"]}, {"$set": {"at": x["at"] - timedelta(days=days)}})


def _fix_facts(client) -> str:
    """录一条事实并存成固定版本，返回 fact_id。"""
    fid = add_fact("星澜", "精华含 5% 烟酰胺", "spec", "https://example.com/SECRET-URL", product_id=PID)["fact_id"]
    r = client.post("/api/facts/versions", headers=_h(client, "rev", "fact_reviewer"), params=P)
    assert r.status_code == 200, r.text
    return fid


# ---- 盲标 ----

def test_next_returns_only_what_the_labeler_may_see(client):
    items = _items(2)
    fid = _fix_facts(client)
    # 别人和机器都标过，标注里带有独特的字样，后面检查它们有没有漏出来
    for d in items:
        d = {**d, "facts_version": col("gold_items").find_one({"item_id": d["item_id"]})["facts_version"]}
        add_label(d, {"type": "ai", "name": "AI-模型甲"}, NO, note="NOTE-机器说没提到")
        add_label(d, {"type": "ai", "name": "AI-模型乙"}, _yes([], recommend="negative"), note="NOTE-机器说负面")
        add_label(d, {"type": "human", "name": "HUMAN-别人"}, _yes([], rank=7), note="NOTE-别人的答案")
    h = _h(client)
    got = _next(client, h)
    assert set(got) == {"item", "why"} and got["why"] is None
    assert set(got["item"]) == {"item_id", "question", "answer", "brand", "brand_match", "facts_version", "facts"}
    assert got["item"]["answer"] == ANSWER
    assert got["item"]["facts"] == [{"fact_id": fid, "fact": "精华含 5% 烟酰胺", "fact_type": "spec", "product_list_complete": False}]

    leaks = ["SRC-", "CASE-", "ENGINE-", "DATE-", "MODEL-", "AI-", "HUMAN-", "NOTE-", "SECRET-", "sealed", "practice",
             "split", "source", "case_type", "group", "labels", "labeler", "verdict", "needs_human", "opened_by", "rank"]
    pages = [client.get("/api/goldset/next", headers=h, params=P).text,
             client.get("/api/goldset/items", headers=h, params=P).text,
             _save(client, h, got["item"]["item_id"], NO).text]
    for text in pages:
        assert not [w for w in leaks if w in text], text
    # 进度只有总数和日期，没有任何题号
    p = _progress(client, h)
    assert datetime.fromisoformat(p.pop("repeat_from")) and p.pop("needs_human") is None and p.pop("by_ai") is None
    assert all(type(v) is int for v in p.values())


def test_items_hides_other_people_until_i_have_labelled(client):
    _items(2)
    _label_all(client, _h(client, "anno2"), _yes(rank=3))
    h = _h(client)
    rows = client.get("/api/goldset/items", headers=h, params=P).json()
    assert rows == [{"item_id": f"i{k:02}", "question": f"第 {k} 个问题？", "labelled": False, "can_open": False,
                     "differs": None, "outdated": None}
                    for k in range(2)]
    _save(client, h, "i00", NO)
    rows = client.get("/api/goldset/items", headers=h, params=P).json()
    assert [(r["labelled"], r["can_open"], r["differs"]) for r in rows] == [(True, True, True), (False, False, None)]


def test_admin_items_show_which_ones_need_attention(client):
    """进度上只有个数，管理员要能从清单里找到是哪几题。"""
    items = _items(3)
    fid = _fix_facts(client)
    at = ANSWER.index(CLAIM)
    cite = _yes([{"span": CLAIM, "start": at, "end": at + len(CLAIM), "verdict": "supported", "fact_id": fid}])
    _save(client, _h(client, "anno2"), "i00", NO)
    _save(client, _h(client), "i00", cite)
    add_label(items[2], {"type": "ai", "name": "模型甲"}, NO)
    add_label(items[2], {"type": "ai", "name": "模型乙"}, _yes([]))
    client.put(f"/api/facts/{fid}", headers=_h(client, "rev", "fact_reviewer"), json={"fact": "精华含 10% 烟酰胺"})

    get = lambda who: client.get("/api/goldset/items", headers=who, params=P).json()  # noqa: E731
    rows = get(_h(client, "boss", "admin"))
    assert [(r["labelled"], r["differs"], r["outdated"], r["needs_human"]) for r in rows] == [
        (False, True, True, False), (False, False, False, False), (False, False, False, True)]
    assert all("needs_human" not in r for r in get(_h(client)))


def test_save_checks_offsets_with_emoji_newlines_and_repeats(client):
    _items(1)
    fid = _fix_facts(client)
    h = _h(client)
    second = ANSWER.index(CLAIM, ANSWER.index(CLAIM) + 1)
    claim = {"span": CLAIM, "start": second, "end": second + len(CLAIM), "verdict": "supported", "error_type": None,
             "fact_id": fid, "time_sensitive": False}
    wide = {**claim, "start": second + 2, "end": second + 2 + len(CLAIM)}  # 前面两个表情，按 JS 的长度算会多 2
    r = _save(client, h, "i00", _yes([wide]))
    assert r.status_code == 422 and "对不上" in r.json()["detail"]
    assert col("gold_labels").count_documents({}) == 0
    assert _save(client, h, "i00", _yes([claim]), note=" 看第二处 ").status_code == 200
    doc = col("gold_labels").find_one({"item_id": "i00"})
    assert doc["answer"]["facts"] == [claim] and doc["note"] == "看第二处"
    assert doc["labeler"] == {"type": "human", "name": "anno1"} and doc["seq"] == 1 and doc["product_id"] == PID
    log = col("audit_logs").find_one({"action": "gold_label_saved"})
    assert log["target"] == "i00" and CLAIM not in str(log)


def test_the_page_cannot_choose_who_labelled_or_when(client):
    _items(1)
    r = _save(client, _h(client), "i00", NO, labeler={"type": "human", "name": "别人"}, kind="final", seq=9)
    assert r.status_code == 200
    doc = col("gold_labels").find_one({})
    assert (doc["labeler"]["name"], doc["kind"], doc["seq"]) == ("anno1", "new", 1)


def test_saving_twice_is_refused(client):
    _items(1)
    h = _h(client)
    assert _save(client, h, "i00").status_code == 200
    assert _save(client, h, "i00").status_code == 409  # 连点两下不会多出一条
    assert col("gold_labels").count_documents({}) == 1


# ---- 跳过和进度 ----

def test_skipped_items_come_last(client):
    _items(3)
    h = _h(client)
    first = _next(client, h)["item"]["item_id"]
    assert _save(client, h, first, None, skipped=True, note="看不懂").status_code == 200
    p = _progress(client, h)
    assert (p["total"], p["todo"], p["skipped"], p["done"]) == (3, 3, 1, 0)
    order = _label_all(client, h)
    assert len(order) == 3 and order[-1] == first
    p = _progress(client, h)
    assert (p["todo"], p["done"], p["by_human"]) == (0, 3, 3)
    assert _next(client, h) == {"item": None, "why": None}


def test_order_does_not_tell_where_the_ais_disagree(client):
    items = _items(4)
    for k in (0, 3):
        add_label(items[k], {"type": "ai", "name": "模型甲"}, NO)
        add_label(items[k], {"type": "ai", "name": "模型乙"}, NO if k == 0 else _yes())
    h, admin = _h(client), _h(client, "boss", "admin")
    p = _progress(client, admin)
    assert (p["needs_human"], p["by_ai"], p["todo"]) == (1, 1, 4)  # 有没有提到都说不拢的，不算有答案
    # 剩下的题全都有分歧时，看个数就能猜出眼前这题，所以只给管理员
    p = _progress(client, h)
    assert p["needs_human"] is None and p["by_ai"] is None  # 总数减去人工和 AI 也能算出来，所以两个都不给
    # 清单按题号排。有分歧的题要是插到前面，和清单一对就露馅了
    assert _label_all(client, h) == ["i00", "i01", "i02", "i03"]
    assert _progress(client, admin)["needs_human"] == 0


# ---- 隔 7 天重标 ----

def test_relabel_after_seven_days_without_the_old_answer(client):
    _items(25)
    h = _h(client)
    _label_all(client, h)
    p = _progress(client, h)
    assert (p["repeat_left"], p["repeat_ready"]) == (20, 0)
    assert datetime.fromisoformat(p["repeat_from"]) > datetime.now(timezone.utc) + timedelta(days=6)
    assert _next(client, h, "repeat")["item"] is None

    _age(6)
    assert _next(client, h, "repeat")["item"] is None
    _age(1)
    assert _progress(client, h)["repeat_ready"] == 20
    picked = set()
    while item := _next(client, h, "repeat")["item"]:
        assert set(item) == {"item_id", "question", "answer", "brand", "brand_match", "facts_version", "facts"}
        assert _save(client, h, item["item_id"], _yes() if not picked else NO).status_code == 200
        picked.add(item["item_id"])
    assert len(picked) == 20
    p = _progress(client, h)
    assert (p["repeat_left"], p["repeat_done"], p["done"]) == (0, 20, 25)
    rows = client.get("/api/goldset/agreement", headers=h, params=P).json()
    assert [(r["kind"], r["n"], r["mention"]["agree"]) for r in rows] == [("repeat", 20, 19)]
    # 抽的是固定的 20 条随机题，不是最早标的 20 条
    assert picked != {f"i{k:02}" for k in range(20)}


# ---- 一致性 ----

def test_agreement_between_people_ignores_answers_set_after_discussion(client):
    _items(2)
    _fix_facts(client)
    a, b = _h(client), _h(client, "anno2")
    _label_all(client, a, NO)
    _label_all(client, b, _yes([]))
    client.post("/api/goldset/items/i00/open", headers=b, params={"confirm": True})
    assert _save(client, b, "i00", NO).status_code == 200  # 商量后定的
    assert col("gold_labels").find_one({"item_id": "i00", "seq": 2})["kind"] == "final"
    rows = client.get("/api/goldset/agreement", headers=a, params=P).json()
    assert len(rows) == 1 and rows[0]["kind"] == "between"
    assert {rows[0]["a"]["name"], rows[0]["b"]["name"]} == {"anno1", "anno2"}
    assert rows[0]["mention"]["agree"] == 0  # 看过对方答案再改的，不能算成一致


def test_annotator_sees_only_own_agreement(client):
    items = _items(1)
    add_label(items[0], {"type": "ai", "name": "模型甲"}, NO)
    add_label(items[0], {"type": "ai", "name": "模型乙"}, _yes())
    _label_all(client, _h(client, "anno2"))
    h = _h(client)
    get = lambda who: client.get("/api/goldset/agreement", headers=who, params=P).json()  # noqa: E731
    assert get(h) == []  # 自己还没标，看不到别人和 AI 之间差多少
    _label_all(client, h)
    assert len(get(h)) == 3 and all("anno1" in (r["a"]["name"], r["b"]["name"]) for r in get(h))
    assert len(get(_h(client, "boss", "admin"))) == 6


# ---- 看详情 ----

def test_opening_a_sealed_item_moves_the_whole_question(client):
    items = _items(3)
    col("gold_items").update_many({"item_id": {"$in": ["i00", "i01"]}}, {"$set": {"group": "q-same"}})
    add_label(items[0], {"type": "ai", "name": "模型甲"}, NO)
    h = _h(client)
    _label_all(client, h)
    r = client.post("/api/goldset/items/i00/open", headers=h).json()
    assert r == {"need_confirm": True, "same_question": 2}  # 先提醒，不给内容
    assert col("gold_items").count_documents({"split": "sealed"}) == 3

    r = client.post("/api/goldset/items/i00/open", headers=h, params={"confirm": True}).json()
    assert r["need_confirm"] is False and r["moved"] == 2
    assert {x["item_id"]: x["split"] for x in col("gold_items").find()} == {"i00": "practice", "i01": "practice", "i02": "sealed"}
    assert [(x["labeler"]["type"], x["seq"]) for x in r["labels"]] == [("ai", 1), ("human", 1)]
    log = col("audit_logs").find_one({"action": "gold_item_opened"})
    assert (log["target"], log["actor"]["username"], log["detail"]) == ("i00", "anno1", {"group": "q-same", "moved_to_practice": 2})
    # 已经在练习份的，再看不用确认
    assert client.post("/api/goldset/items/i01/open", headers=h).json()["moved"] == 0


def test_annotator_must_label_before_seeing_details(client):
    _items(2, split="practice")
    r = client.post("/api/goldset/items/i00/open", headers=_h(client))
    assert r.status_code == 409 and "先" in r.json()["detail"]
    admin = _h(client, "boss", "admin")
    assert client.post("/api/goldset/items/i00/open", headers=admin).status_code == 200
    # 管理员看过答案，这题就不再让他盲标
    assert _label_all(client, admin) == ["i01"]


def _cite(fid: str, verdict: str = "supported", **extra) -> dict:
    at = ANSWER.index(CLAIM)
    return _yes([{"span": CLAIM, "start": at, "end": at + len(CLAIM), "verdict": verdict, "fact_id": fid, **extra}])


def test_half_labelled_item_stays_closed(client):
    """说法还没标，就不能先看别人（或 AI）划了哪些说法。"""
    _items(1)
    h = _h(client)
    _save(client, h, "i00", _yes())
    fid = _fix_facts(client)
    add_label(col("gold_items").find_one({}), {"type": "ai", "name": "模型甲"}, _cite(fid))
    assert _next(client, h)["why"] == "facts_ready"
    r = client.post("/api/goldset/items/i00/open", headers=h, params={"confirm": True})
    assert r.status_code == 409 and CLAIM not in r.text
    row = client.get("/api/goldset/items", headers=h, params=P).json()[0]
    assert row["can_open"] is False and row["differs"] is None
    _save(client, h, "i00", _cite(fid))
    assert client.post("/api/goldset/items/i00/open", headers=h, params={"confirm": True}).status_code == 200


def test_item_sent_back_for_relabelling_is_closed_again(client):
    """事实改了要重标，重标之前看不到别人按新事实标的答案，也不提示和别人不一样。"""
    _items(1)
    fid = _fix_facts(client)
    a, b, rev = _h(client), _h(client, "anno2"), _h(client, "rev", "fact_reviewer")
    for h in (a, b):
        _save(client, h, "i00", _cite(fid))
    client.put(f"/api/facts/{fid}", headers=rev, json={"fact": "精华含 10% 烟酰胺"})
    client.post("/api/facts/versions", headers=rev, params=P)
    _save(client, b, "i00", _cite(fid, "contradicted", error_type="factual"))
    assert _next(client, a)["why"] == "facts_changed"
    assert client.post("/api/goldset/items/i00/open", headers=a, params={"confirm": True}).status_code == 409
    assert client.get("/api/goldset/items", headers=a, params=P).json()[0]["differs"] is None


def test_answer_settled_after_discussion_stands(client):
    """两人不一致、商量定了以后，不再提示不一致；后来的人盲标也盖不掉它。"""
    items = _items(1, split="practice")
    _fix_facts(client)
    a, b = _h(client), _h(client, "anno2")
    _save(client, a, "i00", _yes([], rank=1))
    _save(client, b, "i00", _yes([], rank=2))
    differs = lambda: client.get("/api/goldset/items", headers=a, params=P).json()[0]["differs"]  # noqa: E731
    assert differs() is True
    client.post("/api/goldset/items/i00/open", headers=b)
    _save(client, b, "i00", _yes([], rank=2), note="商量后按第 2")
    assert differs() is False
    _save(client, _h(client, "anno3"), "i00", _yes([], rank=9))
    assert differs() is False and resolve(item_labels(items[0]))["rank"] == 2


# ---- 事实改动 ----

def test_fact_change_shows_labels_to_review(client):
    _items(2)
    fid = _fix_facts(client)
    h = _h(client)
    at = ANSWER.index(CLAIM)
    _save(client, h, "i00", _yes([{"span": CLAIM, "start": at, "end": at + len(CLAIM), "verdict": "supported", "fact_id": fid}]))
    _save(client, h, "i01", _yes([]))
    rev = _h(client, "rev", "fact_reviewer")
    r = client.put(f"/api/facts/{fid}", headers=rev, json={"fact": "精华含 10% 烟酰胺"})
    assert r.json()["labels_to_review"] == 1
    rows = client.get("/api/goldset/items", headers=h, params=P).json()
    assert [r["outdated"] for r in rows] == [True, False] and _progress(client, h)["outdated"] == 1

    v = client.post("/api/facts/versions", headers=rev, params=P).json()
    assert v["goldset_items"] == 2
    got = _next(client, h)
    assert (got["item"]["item_id"], got["why"]) == ("i00", "facts_changed")
    assert got["item"]["facts"][0]["fact"] == "精华含 10% 烟酰胺" and got["item"]["facts_version"] == v["version_id"]


# ---- 权限 ----

GETS = ("next", "progress", "items", "agreement", "runs")


@pytest.mark.parametrize("role", ["operator", "fact_reviewer", "editor", "client"])
def test_other_roles_are_refused(client, role):
    _items(1)
    h = _h(client, f"x-{role}", role)
    assert [client.get(f"/api/goldset/{x}", headers=h, params=P).status_code for x in GETS] == [403] * len(GETS)
    assert _save(client, h, "i00").status_code == 403
    assert client.post("/api/goldset/items/i00/open", headers=h).status_code == 403
    assert col("gold_labels").count_documents({}) == 0


def test_other_brand_and_unknown_id(client):
    _items(1)
    h = _h(client, products=("p-other",))
    assert [client.get(f"/api/goldset/{x}", headers=h, params=P).status_code for x in GETS] == [403] * len(GETS)
    assert _save(client, h, "i00").status_code == 403
    assert client.post("/api/goldset/items/i00/open", headers=h).status_code == 403
    mine = _h(client)
    assert _save(client, mine, "none").status_code == 404
    assert client.post("/api/goldset/items/none/open", headers=mine).status_code == 404
    assert client.get("/api/goldset/next", params=P).status_code == 401


# ---- 成绩 ----

def _run(run_id: str, day: int, value: float | None, **extra) -> dict:
    n = 50 if value is not None else 0
    point = {"value": value, "k": round((value or 0) * n), "n": n, "ci": [0.8, 0.97] if n else None,
             "items": {"right": 46, "wrong": 3, "unavailable": 1}}
    return {"run_id": run_id, "at": datetime(2026, 12, day, tzinfo=timezone.utc), "set": "sealed", "llm": "on", "product_id": PID,
            "model": "本地模型", "code_version": "abc1234", "rule_version": "r9", "fact_versions": ["fv-1"], "items_sha256": "s1",
            "n_items": 50, "n_groups": 20, "label_source": {"ai": 50, "human": 0}, "errors": 1,
            "points": {p: dict(point) for p in ("mention", "recommend", "rank", "fact_extract", "fact_verdict")}, **extra}


def _runs(client, role: str = "annotator") -> list[dict]:
    r = client.get("/api/goldset/runs", headers=_h(client, f"x-{role}", role), params=P)
    assert r.status_code == 200, r.text
    return r.json()


def test_runs_show_scores_interval_and_change(client):
    col("gold_runs").insert_many([_run("a", 1, 0.9), _run("h", 2, 0.5, set="hard", product_id=None), _run("b", 3, 0.92)])
    rows = _runs(client)
    assert [r["run_id"] for r in rows] == ["b", "h", "a"]
    m = rows[0]["points"]["mention"]
    assert (m["value"], m["ci"], m["change"], m["unavailable"]) == (0.92, [0.8, 0.97], 0.02, 1)
    assert rows[1]["points"]["mention"]["change"] is None and rows[2]["points"]["mention"]["change"] is None  # 各比各的
    assert rows[0]["label_source"] == {"ai": 50, "human": 0}


def test_runs_do_not_compare_different_papers(client):
    col("gold_runs").insert_many([_run("a", 1, 0.9), _run("b", 2, 0.5, items_sha256="s2"), _run("c", 3, 0.6, items_sha256="s2", llm="off")])
    c, b, _ = _runs(client)
    assert b["paper_changed"] is True and b["points"]["mention"]["change"] is None
    assert c["paper_changed"] is False and c["points"]["mention"]["change"] is None  # 一次用模型一次不用，不能比


def test_runs_do_not_compare_different_extraction_modes(client):
    col("gold_runs").insert_many([_run("a", 1, 0.9, claim_mode="single"), _run("b", 2, 0.5, claim_mode="steps"),
                                  _run("c", 3, 0.92, claim_mode="single")])
    c, b, _ = _runs(client)
    assert (b["claim_mode"], b["points"]["mention"]["change"], b["paper_changed"]) == ("steps", None, False)
    assert c["points"]["mention"]["change"] == 0.02  # 和第一次比，不和中间那次比


def test_runs_do_not_compare_the_claim_judge_on_and_off(client):
    col("gold_runs").insert_many([_run("a", 1, 0.9, claim_llm="on"), _run("b", 2, 0.5, claim_llm="off"),
                                  _run("c", 3, 0.92, claim_llm="on")])
    c, b, _ = _runs(client)
    assert (b["claim_llm"], b["points"]["mention"]["change"]) == ("off", None)
    assert c["points"]["mention"]["change"] == 0.02


def test_runs_show_who_labelled_and_the_lowest_agreement(client):
    same = {"n": 20, "agree": 20, "rate": 1.0, "kappa": None}
    who = {"type": "human", "name": "NAME-甲"}
    row = {"kind": "repeat", "a": who, "b": who, "n": 20, **dict.fromkeys(("mention", "recommend", "fact_extract", "fact_verdict"), same),
           "rank": {"n": 10, "agree": 9, "rate": 0.9, "kappa": 0.5}}
    source = {"human": 50, "ai": 0, "half": 0, "people": 1, "models": 0}
    col("gold_runs").insert_many([_run("a", 1, 0.9, label_source={**source, "agreement": [row]}),
                                  _run("b", 2, 0.9, label_source={**source, "agreement": []})])
    b, a = _runs(client, "admin")
    assert b["label_source"] == {**source, "agreement": []}
    assert a["label_source"]["agreement"] == [
        {"type": "human", "kind": "repeat", "n": 20, "lowest": {"point": "rank", "rate": 0.9, "agree": 9, "n": 10}}]
    assert "NAME-" not in str(a)
    # 标注员知道 AI 或别人一共有几题不一致，就能猜出眼前这题；和「一致性」那一页同样处理
    assert [r["label_source"] for r in _runs(client)] == [source, source]


def test_runs_never_leak_wrong_items(client):
    secret = {"status": {"i-secret": {"mention": "wrong"}}, "answers": {"i-secret": {"gold": "SECRET-原文"}},
              "wrong_items": ["i-secret"], "gate": {"reasons": ["i-secret 答错了"]}}
    doc = _run("a", 1, 0.9, **secret)
    doc["points"]["mention"]["wrong_ids"] = ["i-secret"]
    col("gold_runs").insert_one(doc)
    r = client.get("/api/goldset/runs", headers=_h(client, "boss", "admin"), params=P)
    assert "secret" not in r.text.lower()


def test_runs_survive_missing_fields(client):
    now = datetime.now(timezone.utc)
    col("gold_runs").insert_many([{"run_id": "x", "product_id": PID}, {"run_id": "y", "product_id": PID, "at": now, "points": {}},
                                  {"run_id": "z", "product_id": PID, "at": now, "points": {"mention": {"value": None, "n": 0}}},
                                  _run("full", 1, 0.9), _run("none", 2, None)])
    rows = {r["run_id"]: r for r in _runs(client)}
    assert len(rows) == 5 and rows["x"]["points"]["mention"] is None
    assert rows["none"]["points"]["mention"]["value"] is None  # 没有数据就是空，不是 0


def test_runs_show_how_many_contradictions_are_real(client):
    run = _run("a", 1, 0.9)
    run["points"]["fact_verdict"]["contradicted"] = {
        "precision": {"value": 0.95, "k": 19, "n": 20, "ci": [0.8, 1.0]}, "recall": {"value": 0.5, "k": 19, "n": 38, "ci": None}}
    col("gold_runs").insert_one(run)
    points = _runs(client)[0]["points"]
    assert points["fact_verdict"]["contradicted"] == {"k": 19, "n": 20}
    assert points["mention"]["contradicted"] is None


def test_runs_of_other_products_are_hidden(client):
    col("gold_runs").insert_many([_run("other", 1, 0.9, product_id="p-other"), _run("nobody", 2, 0.9, product_id=None)])
    assert _runs(client) == []
