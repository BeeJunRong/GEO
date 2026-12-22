"""考试流程和上线检查：封存份只出总分、不写客户的打分数据、变差了要拦下来。"""
from __future__ import annotations

import contextlib
import json
import threading

import httpx
import pytest

from geo.db import COLLECTIONS, col
from geo.evalset.gate import check_release
from geo.evalset.runner import run_exam
from geo.llm import client as llm_client

SECRET = "这句是封存题的回答原文"
META = {"set": "practice", "llm": "off", "model": None, "code_version": "abc1234", "rule_version": "r9",
        "label_source": {"ai": 0, "human": 4}}


def _items(n=4, split="practice", source="real"):
    return [{"item_id": f"{split}-{i}", "source": source, "split": split, "group": f"g{i}", "case_type": "否定句",
             "question": "问什么", "answer": SECRET, "brand": "檬栗", "facts_version": "fv-1"} for i in range(n)]


GOLD = {"mentioned": True, "recommend": "recommend", "rank": None, "facts": [
    {"span": SECRET[:4], "start": 0, "end": 4, "verdict": "supported", "error_type": None, "fact_id": "f-1",
     "time_sensitive": False}]}


def _run(items, system=lambda item, facts: GOLD, **meta):
    return run_exam(items, {i["item_id"]: GOLD for i in items}, {"fv-1": [{"fact_id": "f-1", "fact": "甲"}]},
                    system, {**META, **meta})


def test_run_records_versions_scores_and_every_answer():
    seen = []
    run = _run(_items(), lambda item, facts: seen.append(facts) or GOLD)
    assert seen == [[{"fact_id": "f-1", "fact": "甲"}]] * 4
    assert {k: run[k] for k in META} == META
    assert run["run_id"] and run["at"] and run["fact_versions"] == ["fv-1"]
    assert run["points"]["mention"]["value"] == 1.0
    assert run["answers"]["practice-0"] == {"case_type": "否定句", "gold": GOLD, "output": GOLD, "error": None}
    assert run["status"]["practice-0"]["recommend"] == "right"


@pytest.mark.parametrize("set_name,items", [
    ("sealed", _items(split="sealed")),
    ("practice", _items(3) + _items(1, split="sealed")),  # 混进一条封存题，整份都不给明细
])
def test_sealed_run_only_returns_totals(set_name, items):
    def broken(item, facts):
        if item["item_id"].endswith("0"):
            raise RuntimeError(f"出错的题里有 {item['answer']}")
        return {**GOLD, "recommend": "negative"}
    run = _run(items, broken, set=set_name)
    text = json.dumps(run, ensure_ascii=False, default=str)
    assert "status" not in run and "answers" not in run
    assert SECRET not in text and SECRET[:4] not in text
    assert not any(i["item_id"] in text for i in items)
    assert run["points"]["recommend"]["items"] == {"right": 0, "wrong": len(items) - run["errors"],
                                                   "unavailable": run["errors"]}


def test_crash_on_one_item_is_recorded_as_not_measured():
    def flaky(item, facts):
        if item["item_id"] == "practice-2":
            raise RuntimeError("模型断了")
        return GOLD
    run = _run(_items(), flaky)
    assert run["errors"] == 1 and "模型断了" in run["answers"]["practice-2"]["error"]
    st = run["status"]["practice-2"]
    assert st.pop("claims") == "0" and set(st.values()) == {"unavailable", None}
    assert run["points"]["mention"]["k"] == 3


def test_exam_never_touches_scoring_collections():
    _run(_items())
    assert all(col(c).count_documents({}) == 0 for c in COLLECTIONS)


def test_unknown_fact_version_is_an_error():
    items = _items(1)
    items[0]["facts_version"] = "fv-missing"
    with pytest.raises(KeyError):
        _run(items)


def test_run_counts_items_hit_by_a_dead_model_service(monkeypatch):
    """打分把调用失败都咽下去、记没测到。考试要数得出来有几题是服务的问题。"""
    replies = [httpx.ConnectError("拒绝连接"), httpx.ReadTimeout("超时"), httpx.Response(503),
               httpx.Response(200, json={"choices": [{"message": {"content": "不是 JSON"}}]})]

    def handler(request):
        out = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(llm_client, "_client", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))

    def system(item, facts):
        with contextlib.suppress(llm_client.LLMError):
            llm_client.complete_json("s", "u")
        return GOLD

    assert _run(_items(80), system)["no_service"] == 3  # 答得不好的那些题不算。题要够多，不然会提前结束


def test_workers_answer_at_the_same_time_and_change_nothing(monkeypatch):
    """同时考几题只是快一些：几题真的一起做，成绩和一题一题考的一样，服务出错也记在对的题上。"""
    together = threading.Barrier(3, timeout=10)  # 凑不齐三题一起做就会报错

    def handler(request):
        if b"dead" in request.content:
            raise httpx.ConnectError("拒绝连接")
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr(llm_client, "_client", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))

    def system(item, facts):
        if system.wait:
            together.wait()
        n = int(item["item_id"].split("-")[1])
        with contextlib.suppress(llm_client.LLMError):
            llm_client.complete_json("s", "dead" if n == 4 else "u")
        if n == 2:
            raise RuntimeError("这题出错")
        return {**GOLD, "recommend": "negative"} if n == 1 else GOLD

    runs = []
    for workers in (1, 3):
        system.wait = workers > 1
        runs.append(run_exam(_items(21), {i["item_id"]: GOLD for i in _items(21)}, {"fv-1": []}, system, META, workers=workers))
    for r in runs:
        del r["run_id"], r["at"]
    assert runs[0] == runs[1] and list(runs[0]["answers"]) == list(runs[1]["answers"])
    assert runs[1]["no_service"] == 1 and runs[1]["errors"] == 1


# ---- 上线检查 ----

def _hard(**changed):
    base = {f"hard-{i}": {"mention": "right", "recommend": "wrong", "rank": "unavailable"} for i in range(3)}
    for k, v in changed.items():
        base[k.replace("_", "-")] = v
    return {"set": "hard", "llm": "off", "n_items": len(base), "items_sha256": "h", "status": base, "points": {}}


def test_gate_blocks_when_a_right_hard_item_turns_wrong():
    r = check_release(_hard(hard_1={"mention": "wrong", "recommend": "right", "rank": "unavailable"}), _hard())
    assert not r.ok and len(r.reasons) == 1 and "hard-1" in r.reasons[0] and "提及" in r.reasons[0]


def test_gate_sees_a_lost_claim_inside_an_already_wrong_item():
    """这题本来就有一条判错，整题记「错」。另一条原来判对的现在判错了，也要拦下来。"""
    before = _hard(hard_1={"mention": "right", "fact_verdict": "wrong", "claims": "1011"})
    now = _hard(hard_1={"mention": "right", "fact_verdict": "wrong", "claims": "1101"})
    r = check_release(now, before)
    assert not r.ok and len(r.reasons) == 1 and "hard-1" in r.reasons[0] and "第 3 条" in r.reasons[0]
    assert check_release(before, before).ok


@pytest.mark.parametrize("set_name", ["hard", "sealed", "practice"])
def test_gate_refuses_a_run_with_a_dead_model_service(set_name):
    """2026-12-22 真出过：考到一半服务断了，第一次考没有可比的，照样判了通过。"""
    run = {**_hard(), "set": set_name, "n_items": 60}
    assert check_release({**run, "no_service": 3}, None).ok
    r = check_release({**run, "no_service": 4}, None)
    assert not r.ok and "4 题" in r.reasons[0] and "不算数" in r.reasons[0]


def test_gate_refuses_a_run_where_the_model_gives_nothing_usable():
    """2026-12-22 真出过：模型每次都有回应，但丢掉了系统提示词，54 题里 52 题没有测到，照样判了通过。"""
    def run(unavailable, llm="on"):
        items = {"right": 20 - unavailable, "wrong": 0, "unavailable": unavailable}
        return {**_hard(), "llm": llm, "points": {"mention": {"items": items}, "rank": {"items": items}}}
    assert check_release(run(4), None).ok
    r = check_release(run(5), None)
    assert not r.ok and "5 题" in r.reasons[0] and "不算数" in r.reasons[0]
    assert check_release(run(20, llm="off"), None).ok  # 本来就没用模型


def test_gate_treats_not_measured_as_a_loss():
    assert not check_release(_hard(hard_1={"mention": "unavailable", "recommend": "wrong", "rank": "right"}), _hard()).ok


def test_gate_blocks_when_a_hard_item_disappears():
    now = _hard()
    del now["status"]["hard-2"]
    assert not check_release(now, _hard()).ok


def test_gate_passes_when_nothing_got_worse():
    better = _hard(hard_0={"mention": "right", "recommend": "right", "rank": "right"}, hard_9={"mention": "wrong"})
    assert check_release(better, _hard()).ok
    assert check_release(_hard(), None).ok  # 第一次考，没有可比的


def _sealed(wrong=1, unavailable=0, sha="h", n=50):
    return {"set": "sealed", "llm": "on", "n_items": n, "items_sha256": sha, "points": {
        "mention": {"value": 1.0, "ci": [0.9, 1.0], "items": {"right": n, "wrong": 0, "unavailable": 0}},
        "rank": {"value": 0.9, "ci": [0.8, 1.0], "items": {"right": n - wrong - unavailable, "wrong": wrong, "unavailable": unavailable}}}}


def test_gate_sealed_allows_one_more_error_but_not_two():
    assert check_release(_sealed(2), _sealed(1)).ok
    r = check_release(_sealed(3), _sealed(1))
    assert not r.ok and "位次" in r.reasons[0] and "2" in r.reasons[0]
    assert not check_release(_sealed(1, unavailable=2), _sealed(1)).ok


def test_gate_sees_a_big_drop_even_when_the_same_sealed_items_stay_wrong():
    """每题 5 条说法，上次各对 4 条，这次全错。错题数没变，分数从 80% 掉到 0，不能放行。"""
    items = [{**i, "group": i["item_id"]} for i in _items(12, split="sealed")]
    facts = [{"span": "x", "start": n * 10, "end": n * 10 + 8, "verdict": "supported", "error_type": None,
              "fact_id": "f-1", "time_sensitive": False} for n in range(5)]

    def run(right):
        out = {**GOLD, "facts": [f if n < right else {**f, "verdict": "unverified"} for n, f in enumerate(facts)]}
        return run_exam(items, {i["item_id"]: {**GOLD, "facts": facts} for i in items}, {"fv-1": []},
                        lambda item, _: out, {**META, "set": "sealed"})
    r = check_release(run(0), run(4))
    assert not r.ok and len(r.reasons) == 1 and "事实判定" in r.reasons[0] and "80" in r.reasons[0]
    assert check_release(run(4), run(4)).ok


def test_gate_refuses_to_compare_different_papers():
    assert not check_release(_sealed(sha="other"), _sealed()).ok
    assert not check_release({**_hard(), "llm": "on"}, _hard()).ok
    assert not check_release({**_hard(), "n_items": 0, "status": {}}, None).ok


def _repeat(agree, n=20):
    """一个人重标 n 题，推荐这一项有 agree 题前后一致。"""
    point = {"n": n, "agree": n, "rate": 1.0, "kappa": None}
    who = {"type": "human", "name": "甲"}
    return {"kind": "repeat", "a": who, "b": who, "n": n, **dict.fromkeys(("mention", "rank", "fact_extract", "fact_verdict"), point),
            "recommend": {"n": n, "agree": agree, "rate": agree / n, "kappa": None}}


@pytest.mark.parametrize("set_name", ["sealed", "practice"])
def test_labels_that_change_on_relabelling_cannot_be_used_for_scoring(set_name):
    def run(*rows):
        return {**_sealed(), "set": set_name, "label_source": {"human": 50, "ai": 0, "agreement": list(rows)}}
    assert check_release(run(_repeat(16)), None).ok  # 正好 80%
    r = check_release(run(_repeat(15)), None)
    assert not r.ok and len(r.reasons) == 1 and all(x in r.reasons[0] for x in ("甲", "推荐", "15/20"))
    r = check_release(run(_repeat(15)), None, override_reason="先看个大概")
    assert r.ok and "先看个大概" in r.reasons[-1]
    assert check_release(run(), None).ok  # 没重标过的不拦
    assert check_release(run({**_repeat(3), "kind": "between"}), None).ok  # 两个人之间不一致，是商量定答案，不拦


def test_gate_does_not_compare_different_ways_of_extracting():
    one, steps = {**_sealed(1), "claim_mode": "single"}, {**_sealed(1), "claim_mode": "steps"}
    assert check_release(one, one).ok
    r = check_release(steps, one)
    assert not r.ok and "抽取" in r.reasons[0]


def test_gate_does_not_compare_runs_with_the_claim_judge_on_and_off():
    """文字类说法交不交给模型，事实判定的成绩差很多，不能当成变好或变差。"""
    on, off = ({**_sealed(1), "claim_llm": x} for x in ("on", "off"))
    assert check_release(on, on).ok
    r = check_release(off, on)
    assert not r.ok and "GEO_CLAIM_LLM" in r.reasons[0]


def test_override_needs_a_written_reason():
    now, prev = _sealed(5), _sealed(1)
    assert not check_release(now, prev, override_reason="  ").ok
    r = check_release(now, prev, override_reason="客户当天要用，明天修")
    assert r.ok and any("客户当天要用" in x for x in r.reasons) and len(r.reasons) == 2
