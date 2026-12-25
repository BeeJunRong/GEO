"""没测到就写没测到：模型超时、返回半截或缺目标品牌时，不能补一个第 1 位（PRD 4.1、K5）。"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from geo.db import col
from geo.llm import client as llm_client
from geo.pipeline.run import _score_step
from geo.report import generator
from geo.scoring.persist import carry_over, needs_scoring, score_and_store, score_pairs, unmeasured
from geo.scoring import r4
from geo.scoring.r4 import RULE_VERSION, score_snapshot

ROOT = Path(__file__).resolve().parents[1]
BRAND, PID = "星澜", "p-unavail"
RUBRIC = {"category": "recommend", "basis": "推荐星澜"}
ANSWER = "推荐星澜，也可以看看云岫。"


def _snap(answer: str = ANSWER, sid: str = "s1", **kw) -> dict:
    return {"_id": sid, "question_id": "q1", "product_id": PID, "platform": "doubao", "collect_path": "c_web",
            "scoring_eligible": True, "model_or_product_version": "x", "raw_answer_full": answer,
            "collect_method": "t", "collected_at": datetime.now(timezone.utc), **kw}


@pytest.fixture()
def reply(monkeypatch):
    """换掉网络层，走真实的解析代码。值是模型返回的原文；给异常就抛出，给数字就返回这个 HTTP 状态。"""
    for module in (llm_client, r4):  # 打分看有没有配模型，发请求看地址
        monkeypatch.setattr(module, "llm_conf", lambda: ("http://127.0.0.1/v1", "m", ""))
    box = {"extract": "{}", "rubric": json.dumps(RUBRIC), "judge": "{}", "asked": []}

    def handler(request: httpx.Request) -> httpx.Response:
        system = json.loads(request.content)["messages"][0]["content"]
        step = "rubric" if "分档器" in system else "judge" if "事实核对员" in system else "extract"
        box["asked"].append(step)
        out = box[step]
        if isinstance(out, Exception):
            raise out
        if isinstance(out, int):
            return httpx.Response(out, text="坏了")
        return httpx.Response(200, json={"choices": [{"message": {"content": out}}]})

    real = httpx.Client
    monkeypatch.setattr(llm_client.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))
    return box


@pytest.mark.parametrize("out", [
    pytest.param(httpx.ReadTimeout("超时"), id="超时"),
    pytest.param('{"brands": ["星澜"', id="半截JSON"),
    pytest.param('{"brands": ["星澜"], "facts": [{"category": "成分"}, {"cat', id="半截JSON带右括号"),
    pytest.param('["星澜"]', id="不是对象"),
    pytest.param('{"brands": "星澜", "facts": []}', id="名单不是列表"),
    pytest.param('{"brands": [], "facts": []}', id="空名单"),
    pytest.param('{"brands": ["云岫"], "facts": []}', id="名单缺目标品牌"),
    pytest.param('{"brands": ["星河"], "facts": []}', id="名单是编的"),
])
def test_rank_unavailable(reply, out):
    reply["extract"] = out
    doc, _, back = score_snapshot(_snap(), BRAND)
    assert "rank_pr" not in doc["dimensions"]
    assert doc["rank_status"] == "unavailable"
    assert back["mentions_brand"] is True and back["brand_rank"] is None
    assert doc["total_score"] == pytest.approx((0.35 + 0.25 * 0.7) / 0.6, abs=1e-4)  # 位次不进分子也不进分母


def test_rank_ok_when_measured(reply):
    reply["extract"] = '{"brands": ["云岫", "星澜"], "facts": []}'
    doc, _, back = score_snapshot(_snap(), BRAND)
    assert doc["rule_version"] == RULE_VERSION == "r4.8"
    assert (doc["rank_status"], back["brand_rank"], doc["dimensions"]["rank_pr"]["rank"]) == ("ok", 2, 2)


def test_llm_off_is_unavailable_too():
    doc, _, back = score_snapshot(_snap(), BRAND, llm_enabled=False)
    assert doc["rank_status"] == "unavailable" and back["brand_rank"] is None


def test_not_mentioned_is_measured():
    """没提到品牌是测出来的结果，位次分仍是 0。"""
    doc, _, back = score_snapshot(_snap("云岫不错。"), BRAND, llm_enabled=False)
    assert (doc["rank_status"], doc["dimensions"]["rank_pr"]["score"], back["brand_rank"]) == ("ok", 0.0, None)


def test_facts_status_follows_the_model(reply):
    """「模型没返回」和「回答里没有事实」要分得开。"""
    reply["extract"] = httpx.ReadTimeout("超时")
    assert score_snapshot(_snap(), BRAND)[0]["acc_status"] == "unavailable"
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    assert score_snapshot(_snap(), BRAND)[0]["acc_status"] == "ok"
    for half in ('{"brands": ["星澜"]}', '{"brands": ["星澜"], "facts": "无"}'):   # 名单有了，事实那一半没给
        reply["extract"] = half
        doc = score_snapshot(_snap(), BRAND)[0]
        assert (doc["rank_status"], doc["acc_status"]) == ("ok", "unavailable")


@pytest.mark.parametrize("out", ['{"category": "很好"}', '{"category": "first", "basis"', '[]', '{}'])
def test_bad_rubric_falls_back_to_lexicon(reply, out):
    """分档返回看不懂的内容时走词表，不能悄悄记成中性。"""
    reply["extract"], reply["rubric"] = '{"brands": ["星澜"], "facts": []}', out
    rec = score_snapshot(_snap(), BRAND)[0]["dimensions"]["recommend"]
    assert (rec["category"], rec["method"]) == ("recommend", "lexicon_fallback")


@pytest.mark.parametrize("out", ['{"category": "很好"}', httpx.ReadTimeout("超时")])
def test_unreadable_attitude_is_not_neutral(reply, out):
    """模型没给出档位，词表也读不出来：不能记「中性」，要写没测到，不进总分和平均。"""
    reply["extract"], reply["rubric"] = '{"brands": ["星澜"], "facts": []}', out
    snap = _snap("星澜是一个护肤品牌。")
    doc, _, back = score_snapshot(snap, BRAND)
    assert "recommend" not in doc["dimensions"] and doc["recommend_status"] == "unavailable"
    assert (back["recommend"], back["recommend_method"]) == (None, None)
    assert doc["total_score"] == 1.0
    page = generator.render_html([{"question": {"text": "问"}, "snapshot": snap, "score": doc}], "zh", BRAND, False,
                                 {"natural": 1, "branded": 0})
    assert "1 条没测到推荐态度，不计入平均" in page


def test_service_outage_does_not_use_up_tries(reply):
    """模型服务断了多少次都不算次数，恢复以后要能补上；上面那种超时才算。"""
    col("eval_snapshots").insert_one(_snap())
    snap = col("eval_snapshots").find_one({"_id": "s1"})
    reply["extract"] = httpx.ConnectError("拒绝连接")
    for _ in range(4):
        score_and_store(snap, BRAND, [])
    prev = col("scores").find_one({"snapshot_id": "s1"})
    assert prev["llm_down"] is True and prev["tries"] == 0 and needs_scoring(snap, prev, prev["match_key"])
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    doc = score_and_store(snap, BRAND, [])
    assert doc["llm_down"] is False and doc["rank_status"] == "ok"


WIDE = [{"fact_id": "f-1", "entity": "星澜", "fact": "星澜咖啡机机身很宽，只推荐大户型厨房使用"},
        {"fact_id": "f-2", "entity": "星澜", "fact": "星澜咖啡机售价 299 元"}]
SMALL = "推荐星澜。星澜咖啡机售价 399 元，适合小户型厨房，放在小户型厨房不占地方。"
CLAIMS = json.dumps({"brands": ["星澜"], "facts": [
    {"category": "价格区间", "claim": "星澜咖啡机售价 399 元", "span": "售价 399 元"},
    {"category": "功效宣称", "claim": "星澜咖啡机适合小户型厨房", "span": "适合小户型厨房"},
    {"category": "功效宣称", "claim": "星澜咖啡机放在小户型厨房不占地方", "span": "放在小户型厨房不占地方"}]})
WRONG_SIZE = json.dumps({"basis": "只推荐大户型厨房使用", "verdict": "contradicted", "error_type": "factual"})


@pytest.mark.parametrize("broken", [httpx.ReadTimeout("超时"), httpx.ConnectError("拒绝连接"), 502])
def test_service_failure_while_judging_is_unmeasured(reply, broken):
    """对照资料时模型服务断了：不能算「查不到」照样出分，那样少算一条错误，分数反而更高。"""
    reply |= {"extract": CLAIMS, "judge": broken}
    doc, pending, _ = score_snapshot(_snap(SMALL), BRAND, WIDE)
    assert doc["acc_status"] == "unavailable" and "acc" not in doc["dimensions"]
    assert (doc["acc_items"], doc["acc_risk"], pending) == ([], [], [])  # 只判了一半的不拿出来用
    assert reply["asked"].count("judge") == 1                            # 已经不算数了，不用再等下一条
    assert (doc["rank_status"], doc["recommend_status"]) == ("ok", "ok")
    reply["judge"] = WRONG_SIZE
    doc = score_snapshot(_snap(SMALL), BRAND, WIDE)[0]
    assert doc["acc_status"] == "ok" and len(doc["acc_risk"]) == 3 and doc["dimensions"]["acc"]["score"] == 0


@pytest.mark.parametrize("bad", ["{}", "不是 JSON", '{"basis": "资料里没有的话", "verdict": "contradicted"}'])
def test_unusable_judgement_is_not_a_service_failure(reply, bad):
    """模型有回应、只是内容不能用：这一条记查不到，别的照算。"""
    reply |= {"extract": CLAIMS, "judge": bad}
    doc = score_snapshot(_snap(SMALL), BRAND, WIDE)[0]
    assert doc["acc_status"] == "ok" and [i["verdict"] for i in doc["acc_items"]] == ["contradicted", "unverified", "unverified"]


@pytest.mark.parametrize("broken,tries", [(httpx.ReadTimeout("超时"), 1), (httpx.ConnectError("拒绝连接"), 0)])
def test_failed_judgement_is_filled_in_later(reply, broken, tries):
    col("products").insert_one({"product_id": PID, "name": BRAND})
    col("eval_snapshots").insert_one(_snap(SMALL))
    snap = col("eval_snapshots").find_one({"_id": "s1"})
    reply |= {"extract": CLAIMS, "judge": broken}
    score_and_store(snap, BRAND, WIDE)
    prev = col("scores").find_one({"snapshot_id": "s1"})
    assert (prev["tries"], prev["acc_status"]) == (tries, "unavailable") and needs_scoring(snap, prev, prev["match_key"])
    reply["judge"] = WRONG_SIZE
    assert score_and_store(snap, BRAND, WIDE)["dimensions"]["acc"]["score"] == 0


def test_scores_from_the_previous_rule_are_made_again(reply):
    """抽取说明和「没测到」的口径都变了：r4.6 的分数不能和现在的混在一起，下次打分要重打。"""
    col("products").insert_one({"product_id": PID, "name": BRAND})
    col("questions").insert_one({"question_id": "q1", "text": "问", "question_set_version": "formal", "product_id": PID, "frozen": True})
    col("eval_snapshots").insert_one(_snap(question_set_version="formal", is_sample=False))
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    assert [_score_step("formal", "doubao", PID)["scored"] for _ in range(2)] == [1, 0]
    col("scores").update_one({}, {"$set": {"rule_version": "r4.6"}})
    assert _score_step("formal", "doubao", PID)["scored"] == 1


def test_unmeasured_is_retried_three_times_at_most(reply):
    snap = _snap()
    col("eval_snapshots").insert_one(snap)
    snap = col("eval_snapshots").find_one({"_id": "s1"})
    reply["extract"] = httpx.ReadTimeout("超时")
    for tries in (1, 2, 3):
        prev = col("scores").find_one({"snapshot_id": "s1"})
        assert needs_scoring(snap, prev, prev and prev["match_key"])
        score_and_store(snap, BRAND, [])
        assert col("scores").find_one({"snapshot_id": "s1"})["tries"] == tries
    prev = col("scores").find_one({"snapshot_id": "s1"})
    assert not needs_scoring(snap, prev, prev["match_key"])


def test_measured_is_not_retried(reply):
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    score_and_store(_snap(), BRAND, [])
    prev = col("scores").find_one({"snapshot_id": "s1"})
    assert not needs_scoring(_snap(collected_at=prev["computed_at"]), prev, prev["match_key"])


def test_rescoring_clears_the_mark(reply):
    snap = _snap()
    col("eval_snapshots").insert_one(snap)
    reply["extract"] = httpx.ReadTimeout("超时")
    score_and_store(snap, BRAND, [])
    assert col("eval_snapshots").find_one({"_id": "s1"})["brand_rank"] is None
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    score_and_store(snap, BRAND, [])
    doc = col("scores").find_one({"snapshot_id": "s1", "rule_version": RULE_VERSION})
    assert doc["rank_status"] == "ok" and doc["dimensions"]["rank_pr"]["rank"] == 1
    assert col("eval_snapshots").find_one({"_id": "s1"})["brand_rank"] == 1


def test_rescoring_clears_old_risk(reply):
    """资料改对以后重新打分，上次的矛盾不能留在文档里。"""
    snap = _snap("星澜精华售价 299 元。")
    reply["extract"] = '{"brands": ["星澜"], "facts": [{"category": "价格区间", "claim": "星澜精华售价 299 元", "span": "售价 299 元"}]}'
    for price, risks in ((599, 1), (299, 0)):
        score_and_store(snap, BRAND, [{"fact_id": "f-1", "entity": "星澜", "fact": f"星澜精华售价 {price} 元"}])
        assert len(col("scores").find_one({"snapshot_id": "s1"})["acc_risk"]) == risks


def _rows(reply, *extracts):
    out = []
    for i, ex in enumerate(extracts):
        reply["extract"] = ex
        snap = _snap(sid=f"s{i}")
        out.append({"question": {"text": f"问句{i}"}, "snapshot": snap, "score": score_snapshot(snap, BRAND)[0]})
    return out


def test_report_average_skips_unmeasured(reply):
    rows = _rows(reply, '{"brands": ["云岫", "星澜"], "facts": []}', '{"brands": []}')
    st = generator._stats(rows)
    assert st["pr"] == 0.6309 and st["mr"] == 1.0  # 只平均测到的那一条，不被没测到的拉成一半
    html = generator.render_html(rows, "zh", BRAND, False, {"natural": 2, "branded": 0})
    detail = html[html.index("问句级明细"):]
    assert detail.count("<td>没测到</td>") == 2 and "2（0.6309）" in detail  # 位次，和少了位次的总分


def test_report_all_unmeasured_shows_no_data(reply):
    rows = _rows(reply, '{"brands": []}')
    assert generator._stats(rows)["pr"] is None
    assert "None" not in generator.render_html(rows, "zh", BRAND, False, {"natural": 1, "branded": 0})


def test_replay_accepts_unmeasured(reply):
    spec = importlib.util.spec_from_file_location("replay", ROOT / "scripts" / "replay_r4.py")
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    good, bad = (r["score"] for r in _rows(reply, '{"brands": ["星澜"]}', '{"brands": []}'))
    assert replay.check_doc(good) == [] and replay.check_doc(bad) == []
    assert replay.check_doc({**bad, "rank_status": "ok"}) != []  # 说测到了却没有位次，要报出来


# ---- 按问题类型分配权重（r4.8）----

PRICE = [{"fact_id": "f-1", "entity": "星澜", "fact": "星澜精华售价 599 元"}]
SAID_299 = '{"brands": ["星澜"], "facts": [{"category": "价格区间", "claim": "星澜精华售价 299 元", "span": "售价 299 元"}]}'


def _ask(layer, answer: str = ANSWER) -> dict:
    """库里放一道这种类型的题和它的一个回答。"""
    col("products").insert_one({"product_id": PID, "name": BRAND})
    col("questions").insert_one({"question_id": "q1", "text": "问", "question_set_version": "formal", "product_id": PID,
                                 "frozen": True, "intent_layer": layer})
    snap = _snap(answer, question_set_version="formal", is_sample=False)
    col("eval_snapshots").insert_one(snap)
    return snap


@pytest.mark.parametrize("layer", ["A", "C"])
def test_mistakes_still_reach_review_when_facts_carry_no_weight(reply, layer):
    """「推荐哪个」这类题不拿事实算分，但回答里说错价格照样要有人看到。"""
    reply["extract"] = SAID_299
    doc = score_and_store(_snap("推荐星澜，星澜精华售价 299 元。"), BRAND, PRICE, intent_layer=layer)
    assert doc["dimensions"]["acc"]["weight"] == 0 and doc["score_status"] == "ok"
    assert col("review_queue").count_documents({"open": True}) == 1


def test_facts_not_read_are_retried_even_without_weight(reply):
    """事实没读到要重试；它不占分，所以这条的总分照样能用。"""
    reply["extract"] = '{"brands": ["星澜"], "facts": "坏了"}'
    doc = score_and_store(_snap(), BRAND, [], intent_layer="A")
    prev = col("scores").find_one({"snapshot_id": "s1"})
    assert doc["acc_status"] == "unavailable" and needs_scoring(_snap(collected_at=prev["computed_at"]), prev, prev["match_key"])
    assert not unmeasured(prev)


def test_nothing_to_check_is_not_retried(reply):
    """品牌题里没有能核对的说法，不出分，但再问一遍模型也一样，不重打。"""
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    score_and_store(_snap(), BRAND, [], intent_layer="G")
    prev = col("scores").find_one({"snapshot_id": "s1"})
    assert prev["total_score"] is None and unmeasured(prev)
    assert not needs_scoring(_snap(collected_at=prev["computed_at"]), prev, prev["match_key"])


def test_general_knowledge_questions_stay_out_of_the_average(reply):
    reply["extract"] = '{"brands": ["星澜"], "facts": []}'
    a, f = (score_snapshot(_snap(), BRAND, intent_layer=x)[0] for x in "AF")
    assert score_pairs([a, f]) == [(True, a["total_score"])]


def _as_old(**kw) -> None:
    """把库里的分数改成 r4.7 存的样子。"""
    new = ("intent_layer", "layer_weights", "layer_score", "score_scope", "score_status", "coverage", "core_missing", "mention_status")
    col("scores").update_one({}, {"$set": {"rule_version": "r4.7", **kw}, "$unset": dict.fromkeys(new, "")})


def test_old_scores_are_reweighted_without_asking_the_model(reply):
    """r4.8 只改权重。r4.7 测好的指标直接换算，人工抽检也留着；旧的那份不动，退回旧版还能用。"""
    _ask("A")
    reply["extract"] = '{"brands": ["云岫", "星澜"], "facts": []}'
    want = score_snapshot(_snap(), BRAND, intent_layer="A")[0]
    _score_step("formal", "doubao", PID)
    _as_old(total_score=0.1, manual_review={"agree": True})
    reply["asked"].clear()
    assert carry_over() == 1 and carry_over() == 0
    got = col("scores").find_one({"rule_version": RULE_VERSION})
    assert (got["total_score"], got["dimensions"], got["layer_weights"]) == (want["total_score"], want["dimensions"], want["layer_weights"])
    assert got["manual_review"] == {"agree": True}
    assert col("scores").find_one({"rule_version": "r4.7"})["total_score"] == 0.1
    assert _score_step("formal", "doubao", PID)["scored"] == 0 and not reply["asked"]


def test_changing_the_question_type_reweights_without_the_model(reply):
    _ask("A")
    reply["extract"] = '{"brands": ["云岫", "星澜"], "facts": []}'
    _score_step("formal", "doubao", PID)
    reply["asked"].clear()
    col("questions").update_one({}, {"$set": {"intent_layer": "C"}})
    _score_step("formal", "doubao", PID)
    got = col("scores").find_one({"snapshot_id": "s1"})
    assert (got["intent_layer"], got["dimensions"]["rank_pr"]["weight"]) == ("C", 0.45) and not reply["asked"]
    assert got["total_score"] == score_snapshot(_snap(), BRAND, intent_layer="C")[0]["total_score"]
