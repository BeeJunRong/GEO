"""事实的三元组：自动拆、人工改、要重看、有效期、固定版本。品牌和事实全部虚构。"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import COLLECTIONS, col
from geo.evalset import system
from geo.facts import triples
from geo.facts.store import add_fact, update_triples, usable_facts
from geo.facts.versions import content, create_version
from geo.scoring.persist import load_scoring_inputs

PID = "p-xl"
P = {"product_id": PID}
ME = {"username": "u-1"}


@pytest.fixture
def client():
    with TestClient(app) as c:
        col("products").insert_many([{"product_id": PID, "name": "星澜"}, {"product_id": "p-other", "name": "云杉"}])
        yield c


def _h(client: TestClient, role: str = "fact_reviewer", products: tuple[str, ...] = (PID,)) -> dict:
    name = f"u-{role}"
    col("users").delete_many({"username": name})
    col("users").insert_one({"user_id": name, "username": name, "role": role, "products": list(products),
                             "password_hash": hash_password("pw")})
    r = client.post("/api/auth/login", json={"username": name, "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _fact(text: str = "星澜精华售价 299 元", kind: str = "price") -> str:
    return add_fact("星澜", text, kind, "https://example.com/a", product_id=PID)["fact_id"]


def _get(fid: str) -> dict:
    return col("brand_facts").find_one({"fact_id": fid})


def _row(**kw) -> dict:
    return {"subject": "星澜精华", "attribute": "价格", "value": "299", "unit": "元", "polarity": "+",
            "valid_from": None, "valid_to": None, "scope": [], "rest": "", **kw}


def _put(client, h, fid, rows):
    return client.put(f"/api/facts/{fid}/triples", headers=h, json={"triples": rows})


# ---- 自动拆 ----

@pytest.mark.parametrize("how", ["confirm", "review"])
def test_confirmed_facts_are_split(client, how):
    fid, h = _fact(), _h(client)
    assert _get(fid)["triples"] == [_row()]
    col("brand_facts").insert_one({"fact_id": "f-new", "entity": "星澜", "fact": "星澜精华不含酒精", "fact_type": "claim",
                                   "source_url": "doc://a", "product_id": PID, "confirmed": False})
    rows = {f["fact_id"]: f for f in client.get("/api/facts", headers=h, params=P).json()}
    assert "triples" not in rows["f-new"]                            # 没确认的不拆
    client.post(f"/api/facts/f-new/{how}", headers=h)
    assert _get("f-new")["triples"] == [_row(attribute="成分", value="酒精", unit="", polarity="-")]


def test_confirm_all_splits_too(client):
    fid = _fact()
    col("brand_facts").update_one({"fact_id": fid}, {"$set": {"confirmed": False}, "$unset": {"triples": 1}})
    client.post("/api/facts/confirm_all", headers=_h(client), params=P)
    assert _get(fid)["triples"] == [_row()]


def test_facts_from_before_are_split_when_needed(client):
    col("brand_facts").insert_one({"fact_id": "f-old", "entity": "星澜", "fact": "星澜精华售价 299 元", "fact_type": "price",
                                   "source_url": "doc://a", "product_id": PID, "confirmed": True})
    assert client.get("/api/facts", headers=_h(client), params=P).json()[0]["triples"] == [_row()]
    load_scoring_inputs(PID)
    assert _get("f-old")["triples"] == [_row()]


def test_start_date_comes_from_the_text(client):
    fid = _fact("星澜精华 30ml 从 2026 年 3 月起售价 259 元，此前售价 299 元")
    first, *_, last = _get(fid)["triples"]
    price = next(t for t in _get(fid)["triples"] if t["attribute"] == "价格")
    assert first["value"] == "30" and (price["value"], price["valid_from"], price["scope"]) == ("259", "2026-03-01", ["30ml"])
    assert last["subject"] == "" and "299" in last["value"]          # 没读懂的话也留着


def test_unused_collection_is_gone():
    assert "fact_triples" not in COLLECTIONS


# ---- 人工改 ----

def test_edit_goes_to_history_and_audit(client):
    fid, h = _fact(), _h(client)
    r = _put(client, h, fid, [_row(valid_to="2026-12-31"), _row(attribute="容量", value="30", unit="毫升")])
    assert r.status_code == 200, r.text
    now = _get(fid)
    assert [t["valid_to"] for t in now["triples"]] == ["2026-12-31", None]
    assert now["triples_edited"]["by"] == "u-fact_reviewer" and now["triples_edited"]["at"]
    [old] = client.get(f"/api/facts/{fid}/history", headers=h).json()
    assert old["by"] == "u-fact_reviewer" and old["fact"]["triples"] == [_row()]
    assert col("audit_logs").find_one({"action": "fact_triples_edited", "target": fid})
    # 没改就保存，不留记录
    assert _put(client, h, fid, now["triples"]).status_code == 200
    assert col("fact_history").count_documents({}) == 1


def test_saving_automatic_ones_unchanged_does_not_freeze_them(client):
    fid, h = _fact(), _h(client)
    _put(client, h, fid, _get(fid)["triples"])
    assert not _get(fid).get("triples_edited") and col("fact_history").count_documents({}) == 0


def test_text_change_marks_edited_ones_for_review(client):
    fid, h = _fact(), _h(client)
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "星澜精华售价 199 元"})
    assert [t["value"] for t in _get(fid)["triples"]] == ["199"] and not _get(fid).get("triples_stale")  # 没人改过的跟着原文走
    _put(client, h, fid, [_row(value="199", scope=["30 毫升"])])
    assert _get(fid)["triples"][0]["scope"] == ["30ml"]              # 写法和自动拆的一致
    client.put(f"/api/facts/{fid}", headers=h, json={"source_url": "https://example.com/b"})
    assert not _get(fid)["triples_stale"]
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "星澜精华售价 159 元"})
    assert _get(fid)["triples_stale"] is True and _get(fid)["triples"][0]["value"] == "199"
    # 重看之后保存，标记去掉
    _put(client, h, fid, [_row(value="159")])
    assert _get(fid)["triples_stale"] is False
    # 看过了，觉得不用改，也算重看过
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "星澜精华，售价 159 元"})
    _put(client, h, fid, [_row(value="159")])
    assert _get(fid)["triples_stale"] is False


def test_manual_change_made_during_scoring_is_kept(client, monkeypatch):
    """打分前补拆时，正好有人保存了要点：不能用自动拆的盖掉。"""
    fid, split = _fact(), triples.split
    col("brand_facts").update_one({"fact_id": fid}, {"$unset": {"triples": 1}})

    def slow(f):
        monkeypatch.setattr(triples, "split", split)
        update_triples(fid, [_row(value="1")], ME)
        return split(f)
    monkeypatch.setattr(triples, "split", slow)
    triples.fill(PID)
    assert _get(fid)["triples"] == [_row(value="1")] and _get(fid)["triples_edited"]["by"] == "u-1"


def test_error_counts_only_the_rows_on_the_page():
    """没读懂的分句在页面上不占行，报错里的「第几条」不能把它算进去。"""
    unread = _row(subject="", attribute="描述", value="拍一发三", unit="")
    with pytest.raises(ValueError, match="第 2 条"):
        triples.check([unread, _row(), unread, _row(valid_from="2026-02-01", valid_to="2026-01-01")])


def test_split_again_drops_manual_changes(client):
    fid, h = _fact(), _h(client)
    _put(client, h, fid, [_row(value="1", unit="元")])
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "星澜精华售价 199 元"})
    assert _put(client, h, fid, None).status_code == 200
    f = _get(fid)
    assert f["triples"] == [_row(value="199")] and not f["triples_edited"] and not f["triples_stale"]


@pytest.mark.parametrize("bad", [
    {"subject": ""}, {"attribute": " "}, {"value": ""}, {"polarity": "?"}, {"value": "便宜", "unit": ""}, {"unit": ""},
    {"valid_to": "明年"}, {"valid_from": "2026-06-01", "valid_to": "2026-05-01"}])
def test_bad_triples_are_refused(client, bad):
    fid = _fact()
    r = _put(client, _h(client), fid, [_row(), _row(**bad)])
    assert r.status_code == 422 and "第 2 条" in r.json()["detail"]
    assert _get(fid)["triples"] == [_row()] and col("fact_history").count_documents({}) == 0


def test_permissions(client):
    fid = _fact()
    for role in ("operator", "annotator", "editor", "client"):
        assert _put(client, _h(client, role), fid, [_row()]).status_code == 403
    assert _put(client, _h(client, products=("p-other",)), fid, [_row()]).status_code == 403
    assert _put(client, _h(client), "f-none", [_row()]).status_code == 404
    col("brand_facts").update_one({"fact_id": fid}, {"$set": {"confirmed": False}})
    assert _put(client, _h(client), fid, [_row(value="1")]).status_code == 422   # 没确认的先确认


# ---- 事实内容变了 ----

def test_edited_triples_count_as_changed_content():
    auto = {"entity": "星澜", "fact": "星澜精华售价 299 元"}
    assert content(auto) == content({**auto, "triples": [_row()]})    # 自动拆的跟着原文走，不算改
    edited = {**auto, "triples": [_row(valid_to="2026-12-31")], "triples_edited": {"by": "a"}}
    assert content(auto) != content(edited) != content({**edited, "triples": [_row()]})
    assert content(None) is None


def test_version_keeps_triples_and_date(client):
    fid, h = _fact(), _h(client)
    v = create_version(PID, ME)
    _put(client, h, fid, [_row(valid_to="2026-12-31")])
    v2 = create_version(PID, ME)
    assert v2["version_id"] != v["version_id"]
    assert create_version(PID, ME)["version_id"] == v2["version_id"]
    got = {x["version_id"]: x["facts"][0] for x in col("fact_versions").find()}
    assert got[v["version_id"]]["triples"] == [_row()]
    assert got[v2["version_id"]]["triples"][0]["valid_to"] == "2026-12-31"
    assert got[v2["version_id"]]["as_of"] == triples.today().isoformat()


# ---- 有效期 ----

def test_fixing_a_typo_does_not_bring_an_expired_fact_back(client):
    """过期的价格改了个错字，要点等人重看；重看之前不能又拿去写内容。"""
    fid, h = _fact(), _h(client)
    _put(client, h, fid, [_row(valid_to="2020-01-01")])
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "星澜精华官方售价 299 元"})
    assert _get(fid)["triples_stale"] and usable_facts(PID) == []
    _put(client, h, fid, [_row()])
    assert [f["fact_id"] for f in usable_facts(PID)] == [fid]


def test_page_lists_expired_and_soon(client):
    today = triples.today()
    day = {k: (today + timedelta(days=n)).isoformat() for k, n in (("past", -1), ("now", 0), ("soon", 30), ("later", 31))}
    fid, h = _fact(), _h(client)
    _put(client, h, fid, [_row(value=str(i + 1), valid_to=d) for i, d in enumerate([*day.values(), None])])
    [f] = client.get("/api/facts", headers=h, params=P).json()
    assert [(t["valid_to"], t["expired"]) for t in f["due"]] == [(day["past"], True), (day["now"], False), (day["soon"], False)]


# ---- 能用的事实只从一处取 ----

def _usable(**kw) -> list[str]:
    return sorted(f["fact"] for f in usable_facts(PID, **kw))


def test_usable_facts(client):
    h = _h(client)
    keep, wrong, old, waiting, gone = (_fact(f"星澜精华售价 {n} 元") for n in (299, 399, 499, 599, 699))
    client.post("/api/facts/resolve", headers=h, params={"fact_id": wrong, "keep_id": keep})
    _put(client, h, old, [_row(value="499", valid_to="2020-01-01")])
    col("brand_facts").update_one({"fact_id": waiting}, {"$set": {"confirmed": False}})
    client.delete(f"/api/facts/{gone}", headers=h)
    assert _usable() == ["星澜精华售价 299 元"]
    assert _usable(day=date(2019, 12, 1)) == ["星澜精华售价 299 元", "星澜精华售价 499 元"]
    # 打分和固定版本要留着过期的，才看得出「说的是旧情况」
    assert _usable(expired=True) == ["星澜精华售价 299 元", "星澜精华售价 499 元"]
    assert sorted(f["fact_id"] for f in load_scoring_inputs(PID)[1]) == sorted([keep, old])
    create_version(PID, ME)
    assert sorted(f["fact_id"] for f in col("fact_versions").find_one()["facts"]) == sorted([keep, old])


def test_diagnosis_does_not_count_unusable_facts(client):
    """回答说了裁决为不对的价格，缺口诊断不能当成「事实库里有」。"""
    from geo.diagnosis.engine import diagnose
    keep, wrong = _fact("星澜精华售价 299 元"), _fact("星澜精华售价 399 元")
    client.post("/api/facts/resolve", headers=_h(client), params={"fact_id": wrong, "keep_id": keep})
    col("questions").insert_one({"question_id": "q-1", "text": "精华多少钱", "question_set_version": "formal", "product_id": PID})
    col("eval_snapshots").insert_one({
        "question_id": "q-1", "question_set_version": "formal", "product_id": PID, "platform": "doubao", "collect_round": 1,
        "collect_path": "c_web", "scoring_eligible": True, "raw_answer_full": "星澜精华售价 399 元", "mentions_brand": True, "brand_rank": 1})
    diagnose("formal", "doubao", product_id=PID)
    assert "399" in col("gap_reports").find_one({"gap_type": "fact_support"})["evidence"]


@pytest.mark.parametrize("act", ["keep", "edit", "win"])
def test_overruled_fact_can_come_back(client, act):
    h = _h(client)
    a, b = _fact("星澜精华售价 299 元"), _fact("星澜精华售价 399 元")
    client.post("/api/facts/resolve", headers=h, params={"fact_id": b, "keep_id": a})
    assert _usable() == ["星澜精华售价 299 元"]
    client.put(f"/api/facts/{b}", headers=h, json={"source_url": "https://example.com/b"})
    assert _usable() == ["星澜精华售价 299 元"]                        # 只改来源，裁决不变
    if act == "keep":
        client.post(f"/api/facts/{b}/review", headers=h)
    elif act == "edit":
        client.put(f"/api/facts/{b}", headers=h, json={"fact": "星澜面霜售价 399 元"})
    else:
        client.post("/api/facts/resolve", headers=h, params={"fact_id": a, "keep_id": b})
    assert b in {f["fact_id"] for f in usable_facts(PID)}


def test_question_answering_and_writing_skip_unusable_facts(client, monkeypatch):
    from geo.rag import index, qa
    monkeypatch.setattr(qa.embed, "encode", lambda texts: (_ for _ in ()).throw(RuntimeError))
    h = _h(client)
    keep, wrong, old = (_fact(f"星澜精华售价 {n} 元") for n in (299, 399, 499))
    client.post("/api/facts/resolve", headers=h, params={"fact_id": wrong, "keep_id": keep})
    _put(client, h, old, [_row(value="499", valid_to="2020-01-01")])
    assert [s["locator"] for _, s in qa._collect_items(PID)] == [keep]
    assert [f["fact_id"] for f in index.retrieve("星澜精华售价", min_score=0, product_id=PID)] == [keep]


def test_editing_a_draft_cannot_use_an_overruled_fact(client):
    h = _h(client)
    keep, wrong = _fact("星澜精华售价 299 元"), _fact("星澜精华售价 399 元")
    client.post("/api/facts/resolve", headers=h, params={"fact_id": wrong, "keep_id": keep})
    col("content_drafts").insert_one({"draft_id": "d-1", "product_id": PID, "status": "approved", "title": "价格", "summary": "",
                                      "body_paragraphs": ["星澜精华"], "used_fact_ids": [keep, wrong], "rev": 1})
    body = {"rev": 1, "title": "价格", "summary": ""}
    editor = _h(client, "editor")
    r = client.put("/api/content/drafts/d-1", headers=editor, json={**body, "body_paragraphs": ["星澜精华售价 399 元"]})
    assert r.status_code == 422, r.text
    r = client.put("/api/content/drafts/d-1", headers=editor, json={**body, "body_paragraphs": ["星澜精华售价 299 元"]})
    assert r.status_code == 200, r.text


def test_expired_price_does_not_conflict_with_the_new_one(client):
    h, old = _h(client), _fact("星澜精华售价 299 元")
    assert _get(_fact("星澜精华售价 259 元"))["conflict_flag"] is True
    _put(client, h, old, [_row(valid_to="2020-01-01")])
    assert _get(_fact("星澜精华售价 239 元"))["conflict_flag"] is True      # 和 259 对不上
    client.post("/api/facts/resolve", headers=h, params={
        "fact_id": col("brand_facts").find_one({"fact": "星澜精华售价 259 元"})["fact_id"], "keep_id": old})
    client.delete(f"/api/facts/{col('brand_facts').find_one({'fact': '星澜精华售价 239 元'})['fact_id']}", headers=h)
    assert _get(_fact("星澜精华售价 219 元"))["conflict_flag"] is False     # 剩下的一条过期、一条裁决后不用


# ---- 考试 ----

def test_exam_uses_item_date_then_version_date(monkeypatch):
    seen = []
    monkeypatch.setattr(system, "score_snapshot", lambda snap, *a, **k: (seen.append(snap["collected_at"]),
                        ({"llm_mode": "off", "acc_items": [], "dimensions": {}}, [], {"mentions_brand": False}))[1])
    item = {"item_id": "t-1", "answer": "星澜精华售价 299 元", "brand": "星澜", "brand_match": {"names": ["星澜"]}, "date": "2026-05-10"}
    facts = [{"fact_id": "f-1", "entity": "星澜", "fact": "星澜精华售价 299 元", "confirmed": True, "as_of": "2026-07-01",
              "triples": [_row(valid_to="2026-05-31")]}]
    for it in (item, {**item, "date": "未知"}):
        system.answer_item(it, facts, llm=False)
    system.answer_item({**item, "date": "未知"}, [], llm=False)
    assert seen == ["2026-05-10", "2026-07-01", "未知"]

    monkeypatch.setattr(system, "score_snapshot", lambda *a, **k: ({"llm_mode": "off", "acc_items": [], "dimensions": {}}, [],
                                                                   {"mentions_brand": True}))
    claims = [{"span": "售价 299 元", "start": 4, "claim": "星澜精华售价 299 元", "category": "价格区间"}]
    exam = system.rule_only({"t-1": claims})
    assert exam(item, facts)["facts"][0]["verdict"] == "supported"
    assert exam({**item, "date": "未知"}, facts)["facts"][0]["verdict"] == "unverified"
