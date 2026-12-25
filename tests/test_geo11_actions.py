"""1.1 第三阶段验收（AC14–AC15）：异常通知、负责人确认、专项诊断、转成任务、审稿追溯。品牌、问题和回答都是虚构的。"""
from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest

from geo import alerts, notify
from geo.db import col
from geo.diagnosis import special
from geo.jobs import quota, store, worker
from geo.work import tasks
from tests.test_geo11_results import A, API_P, B, PID, api, ask_question, brand, put, round_job  # noqa: F401  # brand 是自动用的准备数据

URL = "https://open.feishu.cn/open-apis/bot/v2/hook/test-only"


@pytest.fixture(autouse=True)
def sent(monkeypatch, tmp_path):
    """群消息只进这个列表，不发出去。"""
    for name, role in (("boss", "admin"), ("ed", "editor"), ("sh", "fact_reviewer"), ("bz", "annotator")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": [PID], "password_hash": "x"})
    out = []
    monkeypatch.setattr(alerts, "_post", lambda url, text: out.append(text))
    monkeypatch.setattr(alerts.get_settings(), "alert_state_dir", str(tmp_path / "alerts"), raising=False)
    notify.save(URL, None, {"username": "boss"})
    return out


def fall(before=12, after=0, no=2, control=(12, 12), n=12, with_control=True):
    """第 no-1 轮到第 no 轮：q1 从 before 条提到变成 after 条。对照题各 control 条提到。"""
    if not col("questions").find_one({"question_id": "q1"}):
        ask_question("q1", "客厅小怎么选咖啡机")
        if with_control:
            ask_question("c1", is_control=True)
    for r, hits, ctl in ((no - 1, before, control[0]), (no, after, control[1])):
        if col("eval_snapshots").count_documents({"collect_round": r}):
            continue
        for i in range(n):
            put("q1", i < hits, no=r, repeat=i + 1, urls=[A] if r == 1 else [B])
            if with_control:
                put("c1", i < ctl, no=r, repeat=i + 1)
        round_job(r, total=2 * n)
    notify.after_round(job(no))


def job(no):
    return {"platform": API_P, "collect_round": no, "question_set_version": "formal", "product_id": PID}


def cases(api, user="boss"):
    return api("GET", f"/special-diagnoses?product_id={PID}", user).json()


def decide(api, sid, user="boss", **more):
    return api("POST", f"/special-diagnoses/{sid}/decision", user, json={"ok": True, "note": "同意查一下", **more})


# ---- AC14 审批与通知 ----
def test_ac14_a_real_drop_is_told_and_waits_for_the_boss(api, sent, monkeypatch):
    ran = []
    real = special.run_diagnosis
    monkeypatch.setattr(special, "run_diagnosis", lambda *a, **k: ran.append(a) or real(*a, **k))
    fall()
    text = sent[-1]
    assert "提到率变低" in text and "第 1 轮" in text and "第 2 轮" in text and "12/12" in text and "0/12" in text and "共同题 2 道" in text
    assert not any(w in t for t in sent for w in ("星澜", "客厅", PID))
    [c] = cases(api)
    assert c["status"] == "pending" and c["special_id"] in text
    assert (c["base_round"], c["cur_round"], c["base"]["k"], c["cur"]["k"], c["control"]["cur"]["n"]) == (1, 2, 12, 0, 12)
    assert ran == [] and col("diagnose_runs").count_documents({}) == 0 and col("gap_reports").count_documents({}) == 0
    for user, code in (("op", 403), ("ed", 403), ("sh", 403), ("other", 403)):
        assert decide(api, c["special_id"], user).status_code == code, user
    assert ran == [] and cases(api)[0]["status"] == "pending"

    done = decide(api, c["special_id"]).json()
    assert done["status"] == "done" and len(ran) == 1
    assert (done["review"]["by"], done["review"]["note"]) == ("boss", "同意查一下") and done["review"]["at"]
    r = done["result"]
    assert "12/12" in r["text"] and "0/12" in r["text"] and "不能证明" in r["text"]
    assert [q["question_id"] for q in done["questions"]] == ["q1"] and len(done["questions"][0]["cur_ids"]) == 12
    assert r["gaps"] and {s["site"] for s in r["sources"]["gone"]} == {"jia.example"}
    assert col("audit_logs").count_documents({"action": "special_confirmed", "actor.username": "boss"}) == 1
    assert decide(api, c["special_id"]).status_code == 409 and len(ran) == 1  # 不会再跑一次
    assert col("collect_jobs").count_documents({"status": {"$ne": "done"}}) == 0  # 不会自己去复测


def test_the_message_points_at_a_page_that_exists(api, sent):
    """通知里写的地方，要和页面上的名字一样，不然负责人找不到。"""
    fall()
    where = re.search("到「(优化[^」]*)」确认", sent[-1])[1].split(" › ")
    pages = "".join(p.read_text(encoding="utf-8") for p in (Path(__file__).parents[1] / "frontend" / "src").rglob("*.tsx"))
    assert len(where) == 3 and all(f"'{w}'" in pages for w in where)


def test_ac14_only_a_drop_we_can_trust_opens_a_case(api, sent):
    fall(before=12, after=11)
    assert cases(api) == [] and not any("提到率变低" in t for t in sent)


@pytest.mark.parametrize("more,said", [({"with_control": False}, "没有对照题"), ({"control": (12, 0)}, "对照题也在降")])
def test_ac14_without_a_steady_control_it_is_only_told(api, sent, more, said):
    fall(**more)
    assert cases(api) == [] and "提到率变低" in sent[-1] and said in sent[-1]


def test_ac14_too_few_answers_are_not_a_drop(api, sent):
    fall(before=4, after=0, n=4, control=(4, 4))
    assert cases(api) == [] and not any("提到率变低" in t for t in sent)


def test_ac14_same_round_gives_one_case_and_one_run(api, sent):
    fall()
    notify.after_round(job(2)), special.watch(job(2))
    [c] = cases(api)
    got = []
    threads = [threading.Thread(target=lambda: got.append(decide(api, c["special_id"]).status_code)) for _ in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(got) == [200, 409, 409, 409] and col("diagnose_runs").count_documents({}) == 1


def test_ac14_turned_down_runs_nothing(api):
    fall()
    [c] = cases(api)
    assert decide(api, c["special_id"], ok=False, note=" ").status_code == 422  # 不查要写原因
    assert decide(api, c["special_id"], ok=False, note="已知是换了接口").json()["status"] == "rejected"
    assert col("diagnose_runs").count_documents({}) == 0 and decide(api, c["special_id"]).status_code == 409


def test_a_failed_run_can_be_tried_again(api, monkeypatch):
    fall()
    [c] = cases(api)
    with monkeypatch.context() as m:
        m.setattr(special, "run_diagnosis", lambda *a, **k: 1 / 0)
        assert decide(api, c["special_id"]).json()["status"] == "failed"
    assert decide(api, c["special_id"]).json()["status"] == "done"


def test_ac14_retest_still_needs_budget(api, monkeypatch):
    fall()
    decide(api, cases(api)[0]["special_id"])
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key-for-test")
    assert api("PUT", f"/runs/monthly-cap?product_id={PID}&platform={API_P}&limit=0", "boss").status_code == 200
    draft = store.create_draft("formal", API_P, product_id=PID)
    store.confirm(draft["job_id"], None)
    worker.work_once("w")
    now = col("collect_jobs").find_one({"job_id": draft["job_id"]})
    assert (now["status"], now["pause_kind"], now["asked"]) == ("paused", "quota_month", 0) and quota.monthly_cap(API_P, PID) == 0


# ---- AC15 任务到审稿 ----
def make(api, case, user="op", kind="write", qid="q1"):
    return api("POST", "/tasks", user, json={"product_id": PID, "title": "写一篇小客厅咖啡机", "kind": kind, "question_id": qid, "special_id": case["special_id"]})


def test_ac15_two_rounds_one_task_two_pieces_of_evidence(api):
    fall(before=24, after=12, n=24, control=(24, 24))
    [first] = cases(api)
    assert make(api, first).status_code == 422  # 还没确认，不能转任务
    decide(api, first["special_id"])
    a = make(api, first).json()
    assert make(api, first).json()["task_id"] == a["task_id"]  # 重复点
    fall(before=12, after=0, no=3, n=24, control=(24, 24))
    second = next(c for c in cases(api) if c["cur_round"] == 3)
    decide(api, second["special_id"])
    b = make(api, second).json()
    assert b["reused"] and b["task_id"] == a["task_id"] and col("tasks").count_documents({}) == 1
    [t] = api("GET", f"/tasks?product_id={PID}").json()["tasks"]
    assert [(e["special_id"], e["rounds"], e["platform"]) for e in t["evidence"]] == [(first["special_id"], [1, 2], API_P), (second["special_id"], [2, 3], API_P)]
    assert make(api, first, kind="fact").json()["task_id"] != a["task_id"]  # 另一类的事另建


def test_ac15_reviewers_can_trace_the_draft_back(api):
    fall()
    [c] = cases(api)
    decide(api, c["special_id"]), make(api, c)
    mine = {"product_id": PID, "created_at": c["created_at"], "question_id": "q1", "question_text": "客厅小怎么选咖啡机"}
    col("content_drafts").insert_one({**mine, "draft_id": "d1", "status": "approved", "rev": 1, "title": "小客厅咖啡机怎么选", "summary": "看尺寸", "body_paragraphs": ["先量台面。"], "used_fact_ids": []})
    for user, kind in (("ed", "editor"), ("sh", "fact")):
        d = api("GET", "/content/drafts/d1", user).json()
        [e] = d["evidence"]
        assert e["rounds"] == [1, 2] and e["platform_label"].startswith("DeepSeek")
        one = next(x for x in e["answers"] if x["round"] == 2)
        assert one["question"] == "客厅小怎么选咖啡机" and "云杉" in one["text"] and one["urls"] == [B] and one["citation_state"] == "cited" and one["collected_at"]
        assert api("GET", f"/answers/{one['snapshot_id']}", user).status_code == 200
        assert api("POST", "/content/drafts/d1/review", user, json={"kind": kind, "ok": True, "rev": 1}).status_code == 200
    assert api("GET", "/content/drafts/d1", "ed").json()["publishable"]
    assert col("publish_tasks").count_documents({}) == 0 and col("publish_records").count_documents({}) == 0


def test_ac15_a_gap_can_become_a_task_too(api):
    ask_question("q1"), ask_question("q2")
    sid = put("q1", False, urls=[A])
    round_job(1, total=1)
    api("POST", f"/diagnose?platform={API_P}&product_id={PID}")
    gap = col("gap_reports").find_one({"question_id": "q1"})["report_id"]
    body = {"product_id": PID, "title": "补资料", "kind": "fact", "question_id": "q1", "gap_id": gap}
    t = api("POST", "/tasks", json=body).json()
    assert [(e["gap_id"], e["rounds"], e["snapshot_ids"]) for e in t["evidence"]] == [(gap, [1], [sid])]
    assert api("POST", "/tasks", json={**body, "question_id": "q2"}).status_code == 422  # 缺口不是这个问题的
    assert api("POST", "/tasks", "other", json={**body, "product_id": "p-b", "question_id": None}).status_code == 422  # 别的品牌的缺口


def test_two_people_clicking_at_once_make_one_task():
    ask_question("q1")
    got = []
    new = {"title": "写一篇", "kind": "write", "question_id": "q1"}
    threads = [threading.Thread(target=lambda: got.append(tasks.create(PID, new, {"username": "op"})["task_id"])) for _ in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(got) == 6 and len(set(got)) == 1 and col("tasks").count_documents({}) == 1


def test_a_finished_task_cannot_reopen_beside_an_open_one(api):
    ask_question("q1")
    body = {"product_id": PID, "title": "写一篇", "kind": "write", "question_id": "q1"}
    a = api("POST", "/tasks", json=body).json()
    api("PUT", f"/tasks/{a['task_id']}", json={"status": "done"})
    assert api("POST", "/tasks", json=body).json()["task_id"] != a["task_id"]
    r = api("PUT", f"/tasks/{a['task_id']}", json={"status": "todo"})
    assert r.status_code == 422 and "已经有一条" in r.json()["detail"]
