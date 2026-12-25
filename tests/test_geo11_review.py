"""1.1 合并前审查发现的问题（定时采集的在 test_geo11_collect.py）。品牌、问题和回答都是虚构的，不发任何真实请求。"""
from __future__ import annotations

import importlib.util
import json
from datetime import timedelta
from pathlib import Path

from geo.db import col
from geo.diagnosis import special
from geo.diagnosis.engine import run_diagnosis
from geo.report import client, metrics, rivals
from geo.runs.trace import diagnose_runs
from geo.utils.soft_delete import now
from geo.work import topics
from tests.test_geo11_actions import cases, decide, fall, sent  # noqa: F401  # sent 自动用：群消息不发出去
from tests.test_geo11_results import AT, API_P, api, ask_question, brand, put, round_job  # noqa: F401

ROOT = Path(__file__).parents[1]


def full_then_priority():
    ask_question("q1", is_fixed=True), ask_question("q2")
    put("q1", False, no=1), put("q2", True, no=1), put("q1", True, no=2)
    round_job(1, "standard", 2), round_job(2, "priority", 1)


def test_topics_keep_questions_the_priority_round_did_not_ask():
    full_then_priority()
    rows = {r["question_id"]: r for r in topics.matrix("formal", "p-11")["rows"]}
    assert (rows["q1"]["mentioned"], rows["q1"]["asked"]) == (1, 1)  # 用最近一次问的
    assert (rows["q2"]["mentioned"], rows["q2"]["asked"]) == (1, 1)


def test_a_partial_round_does_not_hide_the_other_questions():
    """手动导入只填了一道题，任务上也写着全部题：别的题仍要看上一次问的。"""
    ask_question("q1"), ask_question("q2")
    put("q1", False, no=1), put("q2", True, no=1), put("q1", True, no=2, collect_method="manual_import")
    round_job(1, total=2), round_job(2, total=2, manual=True)
    assert metrics.latest_by_question("formal", API_P, "p-11") == {"q1": [1, 1], "q2": [1, 1]}
    assert metrics.scopes_of("formal", API_P, "p-11") == {1: "standard", 2: "manual"}


def test_topics_look_back_only_so_far():
    ask_question("q1"), ask_question("q2"), ask_question("q9")
    put("q9", no=1), round_job(1)
    for no in range(2, metrics.LOOK_BACK + 2):
        put("q1", no=no), round_job(no)
    assert set(metrics.latest_by_question("formal", API_P, "p-11")) == {"q1"}


def test_topics_always_reach_the_last_full_round():
    """开始时跑过一次全量，之后一直只有每周的重点题：再久也找得到那次全量。"""
    ask_question("q1", is_fixed=True), ask_question("q2")
    put("q1", no=1), put("q2", True, no=1), round_job(1)
    for no in range(2, metrics.LOOK_BACK + 4):
        put("q1", no=no), round_job(no, "priority")
    assert metrics.latest_by_question("formal", API_P, "p-11") == {"q1": [0, 1], "q2": [1, 1]}


def test_opening_a_question_shows_the_round_that_asked_it(api):
    """从选题页点进来，要看得到那个数的依据。"""
    full_then_priority()
    got = api("GET", f"/answers?product_id=p-11&platform={API_P}&question_id=q2").json()
    assert (got["round"], len(got["items"])) == (1, 1)
    assert api("GET", f"/answers?product_id=p-11&platform={API_P}&question_id=q1").json()["round"] == 2
    assert api("GET", f"/answers?product_id=p-11&platform={API_P}").json()["round"] == 2


def test_rivals_list_every_question_but_count_one_round():
    full_then_priority()
    got = rivals.overview("formal", "p-11")
    assert {q["question_id"]: q["asked"] for q in got["questions"]} == {"q1": 1, "q2": 1}
    [p] = got["platforms"]
    assert (p["round"], p["asked"]) == (2, 1)


def test_reports_say_which_questions_were_asked(api):
    """首页只能拿问法范围一样的几轮比，报表要带上范围。"""
    full_then_priority()
    for no, audience in ((1, "internal"), (2, "internal"), (3, "internal"), (2, "client")):
        col("report_runs").insert_one({"run_id": f"r{no}-{audience}", "audience": audience, "review": {"status": "approved"}, "product_id": "p-11", "period": None,
                                       "question_set_version": "formal", "platform": API_P, "collect_round": no, "summary": {"k": 1, "n": 1}, "created_at": AT})
    got = {r["run_id"]: r["scope"] for r in api("GET", "/reports?product_id=p-11").json()}
    assert got == {"r1-internal": "standard", "r2-internal": "priority", "r3-internal": "standard", "r2-client": "priority"}
    col("users").insert_one({"user_id": "cli", "username": "cli", "role": "client", "products": ["p-11"], "password_hash": "x"})
    assert [r["scope"] for r in api("GET", "/reports?product_id=p-11", "cli").json()] == ["priority"]


def test_only_natural_questions_can_be_controls(api):
    ask_question("q1"), ask_question("old", strategy=None)
    ask_question("s1", strategy="scenario"), ask_question("t1", strategy="structured"), ask_question("b1", contains_brand_word=True)

    def save(*ids):
        return api("PUT", "/retest/controls", json={"product_id": "p-11", "question_ids": list(ids)})
    assert save("q1", "old").status_code == 200
    for bad in ("s1", "t1", "b1"):
        r = save("q1", bad)
        assert r.status_code == 422 and "自然原题" in r.json()["detail"]
    assert {q["question_id"] for q in col("questions").find({"is_control": True})} == {"q1", "old"}


def test_recount_from_export_agrees_with_mixed_strategies(api, tmp_path):
    spec = importlib.util.spec_from_file_location("recompute", ROOT / "tools" / "recompute_visibility.py")
    recompute = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recompute)
    ask_question("q1"), ask_question("s1", strategy="scenario"), ask_question("t1", strategy="structured")
    for i in range(5):
        put("q1", i < 1, repeat=i + 1), put("s1", True, repeat=i + 1), put("t1", True, repeat=i + 1)
    r = api("GET", f"/export/raw?product_id=p-11&platform={API_P}")
    rows = [json.loads(x) for x in r.text.splitlines()]
    assert {(x["questionId"], x["strategy"]) for x in rows} == {("q1", "natural"), ("s1", "scenario"), ("t1", "structured")}
    natural, _ = recompute.split(rows, ["星澜"])
    ref = recompute.summarize(natural, ["星澜"], times=10)
    _, mine = client.render(metrics.rows_of("formal", API_P, 1, "p-11"), brand="星澜", words=["星澜"], exclude=[], platform=API_P,
                            collect_round=1, total_questions=1, own_sites=set(), reviewed=[])
    assert (mine["k"], mine["n"]) == (ref["k"], ref["n"]) == (1, 5)
    for x in rows:
        del x["strategy"]
    assert len(recompute.split(rows, ["星澜"])[0]) == 15  # 以前导出的没有这一项，都当自然原题


def test_an_interrupted_case_can_be_confirmed_again(api):
    fall()
    [c] = cases(api)
    started = now() - timedelta(minutes=1)
    col("special_diagnoses").update_one({"special_id": c["special_id"]}, {"$set": {"status": "running", "review": {"by": "boss", "at": started, "ok": True, "note": ""}}})
    assert cases(api)[0]["stuck"] is False and decide(api, c["special_id"]).status_code == 409
    col("special_diagnoses").update_one({"special_id": c["special_id"]}, {"$set": {"review.at": started - special.STUCK}})
    assert cases(api)[0]["stuck"] is True and decide(api, c["special_id"]).json()["status"] == "done"
    page = (ROOT / "frontend/src/components/Specials.tsx").read_text(encoding="utf-8")
    assert "c.stuck" in page


def test_an_older_case_does_not_replace_the_latest_gaps(api):
    fall()
    put("q1", True, no=3), round_job(3)
    newest = run_diagnosis("formal", API_P, product_id="p-11")
    done = decide(api, cases(api)[0]["special_id"]).json()
    assert done["result"]["gaps"] and done["result"]["diagnose_number"] > newest["diagnose_number"]
    scope = {"question_set_version": "formal", "platform": API_P, "product_id": "p-11"}
    assert diagnose_runs(scope)[0]["diagnose_number"] == newest["diagnose_number"]
    listed = api("GET", f"/gaps?product_id=p-11&platform={API_P}").json()
    assert {g["diagnose_number"] for g in listed} <= {newest["diagnose_number"]}
