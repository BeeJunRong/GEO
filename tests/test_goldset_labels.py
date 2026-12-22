"""标注记录：只增不改、以谁为准、什么时候要重标。品牌和回答全部虚构。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from geo.db import col
from geo.evalset import store
from geo.evalset.store import LabelError, add_label, check_answer, load_set, needs_human, resolve
from geo.facts.store import add_fact, resolve_conflict, update_fact
from geo.facts.versions import create_version
from geo.utils.soft_delete import soft_delete

PID = "p-xl"
ANSWER = "星澜精华😀容量 30ml，\n星澜精华售价 299 元。\n星澜精华😀容量 30ml。"
WHO = {"username": "rev"}
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _claim(span: str, verdict: str = "supported", fact_id: str | None = None, nth: int = 1, **extra) -> dict:
    start = -1
    for _ in range(nth):
        start = ANSWER.index(span, start + 1)
    return {"span": span, "start": start, "end": start + len(span), "verdict": verdict, "error_type": None,
            "fact_id": fact_id, "time_sensitive": False, **extra}


def _answer(facts: list | None = [], **extra) -> dict:  # noqa: B006
    return {"mentioned": True, "recommend": "recommend", "rank": 1, "facts": facts, **extra}


NOT_MENTIONED = {"mentioned": False, "recommend": None, "rank": None, "facts": []}


def _item(item_id: str = "i1", **extra) -> dict:
    doc = {"item_id": item_id, "source": "real", "split": "practice", "group": f"q-{item_id}", "question": "推荐哪个？",
           "answer": ANSWER, "brand": "星澜", "product_id": PID, "facts_version": None, **extra}
    col("gold_items").insert_one(dict(doc))
    return doc


@pytest.fixture
def fact() -> str:
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    return add_fact("星澜", "精华容量 30ml", "spec", "https://example.com/a", product_id=PID)["fact_id"]


def _version() -> str:
    return create_version(PID, WHO)["version_id"]


# ---- 校验 ----

def test_span_is_checked_against_the_original_text():
    ok = _claim("星澜精华😀容量 30ml", fact_id="f-1", nth=2)  # 表情在 Python 里算一个字
    got = check_answer(_answer([ok]), ANSWER, {"f-1"})
    assert got["facts"] == [ok]
    for bad in ({**ok, "start": ok["start"] + 1, "end": ok["end"] + 1},  # 网页按两个字算表情时就会这样错位
                {**ok, "end": 999}, {**ok, "start": -5}, {**ok, "start": 3, "end": 3, "span": ""},
                {**ok, "span": "没有这句"}, {**ok, "start": "0"}):
        with pytest.raises(LabelError, match="第 1 条"):
            check_answer(_answer([bad]), ANSWER, {"f-1"})


@pytest.mark.parametrize("answer", [
    {**NOT_MENTIONED, "recommend": "recommend"}, {**NOT_MENTIONED, "rank": 1},
    {**NOT_MENTIONED, "facts": [_claim("售价 299 元", "unverified")]},
    _answer(recommend=None), _answer(recommend="还行"), _answer(rank=0), _answer(rank=True), _answer(rank="1"),
    _answer(mentioned="是"), {}, _answer(facts="没有"),
    _answer([_claim("售价 299 元", "对")]),
    _answer([_claim("售价 299 元", "supported")]),                       # 支持要选依据
    _answer([_claim("售价 299 元", "supported", "f-none")]),             # 依据不在这一版事实库里
    _answer([_claim("售价 299 元", "contradicted", "f-1")]),             # 矛盾要选错在哪
    _answer([_claim("售价 299 元", "contradicted", "f-1", error_type="别的")]),
    _answer(["售价 299 元"]), _answer([None]),                            # 模型标注时可能给出这种残缺的结果
    _answer([_claim("售价 299 元", "supported", ["f-1"])]),
])
def test_bad_answers_are_rejected(answer):
    with pytest.raises(LabelError):
        check_answer(answer, ANSWER, {"f-1"})


def test_answer_is_cleaned_to_the_agreed_format():
    raw = _answer([_claim("售价 299 元", "unverified", "f-1", error_type="factual", time_sensitive=1, note="多余")], extra=1)
    got = check_answer(raw, ANSWER, {"f-1"})
    assert set(got) == {"mentioned", "recommend", "rank", "facts"}
    # 查不到就没有依据和错误类型
    assert got["facts"] == [_claim("售价 299 元", "unverified", time_sensitive=True)]
    assert check_answer(_answer(rank=None), ANSWER, {"f-1"})["rank"] is None


def test_claims_wait_until_facts_are_fixed():
    assert check_answer(_answer(facts=None), ANSWER, None)["facts"] is None
    with pytest.raises(LabelError, match="固定版本"):
        check_answer(_answer([_claim("售价 299 元", "unverified")]), ANSWER, None)
    assert check_answer(NOT_MENTIONED, ANSWER, None) == NOT_MENTIONED  # 没提到就没有说法可标，不用等


# ---- 只增不改 ----

def test_labels_are_only_added():
    item, who = _item(), {"type": "human", "name": "甲"}
    a = add_label(item, who, _answer(facts=None))
    b = add_label(item, who, NOT_MENTIONED, note="看错了")
    c = add_label(item, {"type": "ai", "name": "模型甲"}, NOT_MENTIONED)
    assert [a["seq"], b["seq"], c["seq"]] == [1, 2, 1] and len({x["label_id"] for x in (a, b, c)}) == 3
    rows = list(col("gold_labels").find({"item_id": "i1"}))
    assert len(rows) == 3 and rows[0]["answer"]["mentioned"] is True  # 第一次的还在
    assert set(a) >= {"label_id", "item_id", "product_id", "labeler", "guideline", "seq", "at", "answer", "skipped", "note"}


def test_two_saves_at_the_same_moment_leave_one_label(monkeypatch):
    """两个请求都过了「还没标」的检查：后存的要被拒绝，不能多出一条。"""
    item, real = _item(), store.check_answer

    def other_request_gets_in_first(*args):
        monkeypatch.setattr(store, "check_answer", real)
        store.save_answer(item, "甲", NOT_MENTIONED)
        return real(*args)

    monkeypatch.setattr(store, "check_answer", other_request_gets_in_first)
    with pytest.raises(store.NotYourTurn):
        store.save_answer(item, "甲", _answer(facts=None))
    assert [x["answer"] for x in col("gold_labels").find()] == [NOT_MENTIONED]


# ---- 以谁为准 ----

def _label(kind: str, name: str, answer: dict | None, day: int = 0, skipped: bool = False, **extra) -> dict:
    return {"item_id": "i1", "labeler": {"type": kind, "name": name}, "answer": answer, "skipped": skipped, "kind": "new",
            "at": T0 + timedelta(days=day), "seq": 1, "facts_version": None, "guideline": store.GUIDELINE, **extra}


def test_resolve_prefers_human_then_newest():
    ai, h1, h2 = _answer(), _answer(rank=2), _answer(rank=3)
    assert resolve([]) is None
    assert resolve([_label("ai", "模型甲", ai, 5)]) == {**ai, "skip": []}
    assert resolve([_label("ai", "模型甲", ai, 5), _label("human", "甲", h1, 1)]) == h1  # 人工早也优先
    labels = [_label("human", "乙", h2, 3), _label("human", "甲", h1, 1), _label("ai", "模型甲", ai, 9)]
    assert resolve(labels) == resolve(labels[::-1]) == h2  # 和传入顺序无关
    assert resolve([_label("human", "甲", None, 9, skipped=True), _label("ai", "模型甲", ai)]) == {**ai, "skip": []}  # 跳过不算


def test_two_ais_count_only_where_they_agree():
    a = _answer([_claim("容量 30ml"), _claim("售价 299 元", time_sensitive=True)])
    b = _answer([_claim("容量 30ml", "contradicted", "f1", error_type="factual"), _claim("售价 299 元"),
                 _claim("容量 30ml", nth=2)], rank=2)
    one, two = _label("ai", "模型甲", a, 1), _label("ai", "模型乙", b, 2)
    got = resolve([one, two])
    assert needs_human([one, two]) and got["skip"] == ["rank"] and got["recommend"] == "recommend"
    assert [(f["disputed"], f["time_sensitive"]) for f in got["facts"]] == [(True, False), (False, True), (True, False)]
    # 同一个模型重跑一遍，只看最近一次
    fixed = [one, two, _label("ai", "模型乙", a, 3)]
    assert not needs_human(fixed) and resolve(fixed)["skip"] == []
    # 人标完以后只看人的
    human = [one, two, _label("human", "甲", _answer(rank=4), 0)]
    assert not needs_human(human) and resolve(human) == _answer(rank=4)


def test_two_ais_without_common_ground_give_no_answer():
    one = _label("ai", "模型甲", _answer(), 1)
    assert resolve([one, _label("ai", "模型乙", NOT_MENTIONED, 2)]) is None  # 有没有提到都说不拢
    assert resolve([one, _label("ai", "模型乙", _answer(facts=None), 2)]) is None  # 另一个还没标说法
    assert resolve([one, {**_label("ai", "模型乙", _answer(), 2), "facts_version": "fv-2"}]) is None  # 对着不同版本的事实


def test_half_done_human_label_still_decides_the_first_three():
    """事实还没固定版本时，人只标了提及、推荐、位次：这三项以人为准，说法用两个 AI 一致的。"""
    half = _label("human", "甲", _answer(None, recommend="mentioned_only", rank=3), 3)
    one = _label("ai", "模型甲", _answer([_claim("容量 30ml"), _claim("售价 299 元")]), 1)
    two = _label("ai", "模型乙", _answer([_claim("容量 30ml"), _claim("售价 299 元", "unverified")], rank=2), 2)
    got = resolve([half, one, two])
    assert (got["mentioned"], got["recommend"], got["rank"]) == (True, "mentioned_only", 3)
    assert [f["disputed"] for f in got["facts"]] == [False, True]
    assert "skip" not in got  # 位次两个 AI 说不拢，但人已经定了，照常计分
    # AI 给不出能用的说法时，说法没有标准答案，不能当成「没有说法」
    no = _label("ai", "模型丙", NOT_MENTIONED, 4)
    for others in ([], [no], [one, no], [_label("ai", "模型甲", _answer(None))]):
        assert resolve([half, *others]) == half["answer"]
    # 人标完整以后只看人的
    assert resolve([half, one, _label("human", "甲", _answer(rank=4), 5)]) == _answer(rank=4)


# ---- 事实改了要重看 ----

def test_editing_a_cited_fact_marks_labels(fact):
    other = add_fact("星澜", "2013 年上市", "claim", "https://example.com/a", product_id=PID)["fact_id"]
    vid = _version()
    cites = _item("i1", facts_version=vid)
    plain = _item("i2", facts_version=vid)
    add_label(cites, {"type": "ai", "name": "模型甲"}, _answer([_claim("容量 30ml", fact_id=fact)]))
    add_label(plain, {"type": "human", "name": "甲"}, _answer([_claim("售价 299 元", "unverified")]))
    assert store.outdated_items(PID) == []

    update_fact(other, {"fact": "2014 年上市"}, WHO)            # 没引用到的事实改了，不影响
    update_fact(fact, {"source_url": "https://example.com/b"}, WHO)  # 只换来源，内容没变
    assert store.outdated_items(PID) == []
    update_fact(fact, {"fact": "精华容量 50ml"}, WHO)
    assert store.outdated_items(PID) == ["i1"]
    update_fact(fact, {"fact": "精华容量 30ml"}, WHO)           # 改回去就不用重看了
    assert store.outdated_items(PID) == []
    soft_delete("brand_facts", {"fact_id": fact})
    assert store.outdated_items(PID) == ["i1"]


def test_fact_dropped_after_settling_a_conflict_marks_labels(fact):
    """两条事实冲突，裁决后不用的那条还在库里，但打分已经不看它：引用它的标注要重看。"""
    other = add_fact("星澜", "精华容量 50ml", "spec", "https://example.com/b", product_id=PID)["fact_id"]
    add_label(_item("i1", facts_version=_version()), {"type": "human", "name": "甲"}, _answer([_claim("容量 30ml", fact_id=fact)]))
    assert store.outdated_items(PID) == []
    resolve_conflict(other, fact)  # 不用的是另一条，没影响
    assert store.outdated_items(PID) == []
    resolve_conflict(fact, other)
    assert store.outdated_items(PID) == ["i1"]


def test_new_version_sends_changed_items_back_to_the_queue(fact):
    _item("i1"), _item("i2")
    store.use_version(PID, _version())
    for i in ("i1", "i2"):
        store.save_answer(col("gold_items").find_one({"item_id": i}), "甲",
                          _answer([_claim("容量 30ml", fact_id=fact)] if i == "i1" else []))
    assert store.next_item(PID, "甲") is None
    update_fact(fact, {"fact": "精华容量 50ml"}, WHO)
    assert store.next_item(PID, "甲") is None  # 题目还对着旧版本，现在重标也没用
    store.use_version(PID, _version())
    item, why = store.next_item(PID, "甲")
    assert (item["item_id"], why) == ("i1", "facts_changed")
    store.save_answer(item, "甲", _answer([_claim("容量 30ml", "contradicted", fact, error_type="factual")]))
    assert store.next_item(PID, "甲") is None and store.outdated_items(PID) == []


def test_half_done_items_come_back_after_facts_are_fixed(fact):
    _item("i1"), _item("i2")
    for i, a in (("i1", _answer(facts=None)), ("i2", NOT_MENTIONED)):
        store.save_answer(col("gold_items").find_one({"item_id": i}), "甲", a)
    assert store.next_item(PID, "甲") is None
    store.use_version(PID, _version())
    item, why = store.next_item(PID, "甲")
    assert (item["item_id"], why) == ("i1", "facts_ready")  # 没提到品牌的那题不用再标


# ---- 标注规则改了 ----

def test_new_guideline_sends_opened_items_back_too(monkeypatch):
    """试标后讨论分歧要打开详情。规则改好以后，这些题也要按新规则再标一遍。"""
    for i in ("i1", "i2", "i3"):
        _item(i)
    get = lambda i: col("gold_items").find_one({"item_id": i})  # noqa: E731
    for name in ("甲", "乙"):
        for i in ("i1", "i2"):
            store.save_answer(get(i), name, NOT_MENTIONED)
    store.open_item(get("i1"), {"username": "甲"})
    store.save_answer(get("i1"), "甲", NOT_MENTIONED, note="商量后定的")
    store.open_item(get("i3"), {"username": "甲"})  # 没标过就看了的，规则改了也不再给他标
    assert store.next_item(PID, "甲") is None and len(store.load_set(PID, "practice")[0]) == 2

    monkeypatch.setattr(store, "GUIDELINE", "g0.2")
    assert store.load_set(PID, "practice")[0] == []  # 按旧规则标的不拿去考试
    assert store.consistency(PID) == []              # 一致率也按新规则重新算
    seen = []
    while got := store.next_item(PID, "甲"):
        assert got[1] == "guideline_changed"
        seen.append(got[0]["item_id"])
        store.save_answer(got[0], "甲", _answer(None))
    assert seen == ["i1", "i2"]
    assert [x["kind"] for x in col("gold_labels").find({"guideline": "g0.2"})] == ["redo", "new"]
    # 商量定的那次是按旧规则定的，盖不住新规则下标的
    items, golds, _ = store.load_set(PID, "practice")
    assert len(items) == 2 and all(g["mentioned"] for g in golds.values())


def test_relabelling_an_opened_item_is_not_a_settled_answer(monkeypatch):
    """看过详情的人按新规则重标，是他自己的答案，不是商量的结果：和别人不一样时照样要提示。"""
    _item("i1")
    get = lambda: col("gold_items").find_one({"item_id": "i1"})  # noqa: E731
    differs = lambda: store.item_list(PID, "甲", admin=True)[0]["differs"]  # noqa: E731
    for name in ("甲", "乙"):
        store.save_answer(get(), name, NOT_MENTIONED)
    store.open_item(get(), {"username": "甲"})
    monkeypatch.setattr(store, "GUIDELINE", "g0.2")
    store.save_answer(get(), "甲", _answer(None, rank=1))
    store.save_answer(get(), "乙", _answer(None, rank=2))
    assert differs() is True and store.resolve(store.item_labels(get()))["rank"] == 2
    assert store.consistency(PID) == []  # 甲看过答案，不算进一致率
    store.save_answer(get(), "甲", _answer(None, rank=1), note="商量后定的")
    assert differs() is False and store.resolve(store.item_labels(get()))["rank"] == 1


def test_repeat_check_starts_over_after_a_new_guideline(monkeypatch):
    """前后不一致就要改规则。改完还按旧规则那次算，就永远过不去了。"""
    _item("i1")
    who = {"type": "human", "name": "甲"}
    add_label(_item("i2"), who, NOT_MENTIONED)
    add_label(col("gold_items").find_one({"item_id": "i2"}), who, _answer(None), kind="repeat")
    assert store.consistency(PID)[0]["mention"]["rate"] == 0
    monkeypatch.setattr(store, "GUIDELINE", "g0.2")
    assert store.consistency(PID) == []
    p = store.progress(PID, "甲")
    assert (p["repeat_done"], p["repeat_left"]) == (0, 2)


# ---- 给考试用 ----

def test_answer_based_on_a_changed_fact_is_not_used_in_exams(fact):
    """答案是照旧事实标的，题目已经换成新版本：拿来考会把答对的判成答错。"""
    _item("i1", facts_version=_version())
    add_label(col("gold_items").find_one({}), {"type": "human", "name": "甲"}, _answer([_claim("容量 30ml", fact_id=fact)]))
    update_fact(fact, {"fact": "精华容量 50ml"}, WHO)
    assert len(store.load_set(PID, "practice")[0]) == 1  # 还没存新版本，题目和答案对的都是旧版，照常考
    store.use_version(PID, _version())
    items, golds, source = store.load_set(PID, "practice")
    assert (items, golds, source["human"], source["people"]) == ([], {}, 0, 0)


def test_first_three_still_count_when_the_ai_part_is_out_of_date(fact):
    """说法是 AI 标的，它引用的事实改了：人标的前三项不受影响，只有说法不考。"""
    half = _answer(None, recommend="negative")
    add_label(_item("i1"), {"type": "human", "name": "甲"}, half)
    store.use_version(PID, _version())
    for m in ("模型甲", "模型乙"):
        add_label(col("gold_items").find_one(), {"type": "ai", "name": m}, _answer([_claim("容量 30ml", fact_id=fact)]))
    assert store.load_set(PID, "practice")[1]["i1"]["facts"]
    update_fact(fact, {"fact": "精华容量 50ml"}, WHO)
    store.use_version(PID, _version())
    _, golds, source = store.load_set(PID, "practice")
    assert golds == {"i1": half} and (source["human"], source["ai"], source["half"], source["models"]) == (1, 0, 0, 0)
    assert store.outdated_items(PID) == ["i1"]


def test_only_people_who_labelled_this_half_count_towards_its_consistency():
    """丙只标过练习份、前后不一致：不能因此拦住封存份的考试。"""
    practice, sealed = _item("i1"), _item("i2", split="sealed")
    add_label(sealed, {"type": "human", "name": "甲"}, NOT_MENTIONED)
    for kind, answer in (("new", NOT_MENTIONED), ("repeat", _answer(None))):
        add_label(practice, {"type": "human", "name": "丙"}, answer, kind=kind)
    assert store.load_set(PID, "sealed")[2]["agreement"] == []
    assert [r["a"]["name"] for r in store.load_set(PID, "practice")[2]["agreement"]] == ["丙"]


def test_load_set_says_who_labelled_and_how_consistent(fact):
    """成绩要写明由几个人、几个模型标的，前后有多一致。"""
    vid = _version()
    i1, i2, i3 = (_item(i, facts_version=vid) for i in ("i1", "i2", "i3"))
    a, b = {"type": "human", "name": "甲"}, {"type": "human", "name": "乙"}
    m1, m2 = {"type": "ai", "name": "模型甲"}, {"type": "ai", "name": "模型乙"}
    for who in (a, b, m1, m2):
        add_label(i1, who, _answer())
    for who in (m1, m2):
        add_label(i2, who, _answer(rank=2))
        add_label(i3, who, _answer(rank=2))
    add_label({**i3, "facts_version": None}, a, _answer(None))  # 事实固定以前标的，只有前三项
    source = store.load_set(PID, "practice")[2]
    assert {k: source[k] for k in ("human", "ai", "half", "people", "models")} == {
        "human": 1, "ai": 2, "half": 1, "people": 2, "models": 2}
    # 人和 AI 之间差多少，说明不了标注可不可靠，不列
    assert [(r["kind"], r["a"]["name"], r["b"]["name"]) for r in source["agreement"]] == [
        ("between", "甲", "乙"), ("between", "模型甲", "模型乙")]
    col("gold_items").update_one({"item_id": "i2"}, {"$set": {"split": "sealed"}})
    source = store.load_set(PID, "sealed")[2]
    assert (source["people"], source["models"]) == (0, 2)
    assert [r["a"]["type"] for r in source["agreement"]] == ["ai"]  # 这份题没用到人的答案


def test_load_set_gives_only_finished_items_of_one_half(fact):
    vid = _version()
    i1, i2, i3, _ = (_item(i, split=split, facts_version=vid) for i, split in
                     (("i1", "sealed"), ("i2", "sealed"), ("i3", "practice"), ("i4", "sealed")))
    add_label(i1, {"type": "human", "name": "甲"}, _answer())
    add_label(i2, {"type": "ai", "name": "模型甲"}, NOT_MENTIONED)
    add_label(i3, {"type": "human", "name": "甲"}, _answer())
    items, golds, source = store.load_set(PID, "sealed")
    assert [i["item_id"] for i in items] == ["i1", "i2"] and set(golds) == {"i1", "i2"}
    assert (source["human"], source["ai"], source["half"]) == (1, 1, 0)
    assert "_id" not in items[0] and "opened_by" not in items[0]
