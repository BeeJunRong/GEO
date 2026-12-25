"""1.1 第一阶段验收（AC01–AC07）：题库分层、周月调度、无密钥、预算。品牌、问题和回答都是虚构的，不发任何真实请求。"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.collector import api_engines, doubao, manual
from geo.collector.answers import Answer
from geo.collector.platforms import AUTO
from geo.db import col
from geo.jobs import estimate as est
from geo.jobs import machines, quota, schedule, store, worker
from geo.questions import ai_gen, rules

PID = "p-11"
NOW = datetime(2030, 3, 13, 1, 0, tzinfo=timezone.utc)  # 星期三，北京时间 9 点
BJ = quota.BEIJING
CHANNELS = ("doubao_api", "deepseek_api", "doubao")


def bank(pid: str = PID, dynamic: int = 10) -> None:
    """11 道固定题、4 道对照题、10 道动态题。"""
    kinds = [{"is_fixed": True}] * 11 + [{"is_control": True}] * 4 + [{}] * dynamic
    for i, extra in enumerate(kinds, 1):
        col("questions").insert_one({
            "question_id": f"{pid}-q{i}", "text": f"第 {i} 个虚构问题", "question_set_version": "formal", "frozen": True, "product_id": pid,
            "intent_layer": "A", "contains_brand_word": False, "strategy": "natural", **extra})


def extra_question(qid: str, strategy: str) -> None:
    col("questions").insert_one({"question_id": qid, "text": f"{strategy} {qid}", "question_set_version": "formal", "frozen": True, "product_id": PID,
                                 "intent_layer": "B", "contains_brand_word": False, "strategy": strategy})


@pytest.fixture(autouse=True)
def env(monkeypatch):
    col("products").insert_many([{"product_id": PID, "name": "星澜", "category": "扫地机器人"}, {"product_id": "p-b", "name": "青禾", "category": "扫地机器人"}])
    for name, role, products in (("boss", "admin", []), ("op", "operator", [PID])):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": products, "password_hash": hash_password("pw")})
    st = SimpleNamespace(now=NOW, alerts=[])
    for mod in (store, quota, schedule, machines):
        monkeypatch.setattr(mod, "_now", lambda: st.now)
    for key in ("ARK_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(key, "fake-key-for-test")
    monkeypatch.setattr(store, "send_alert", lambda *a: st.alerts.append(a) or True)
    monkeypatch.setattr(schedule, "send_alert", lambda *a: st.alerts.append(a) or True)
    monkeypatch.setattr(doubao, "has_browser", lambda: True)
    monkeypatch.setattr(api_engines, "_post", lambda *a: pytest.fail("不能访问上游"))
    return st


@pytest.fixture
def api():
    with TestClient(app) as c:
        def call(method, path, user="op", **kw):
            token = sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


def plan(api, **more):
    r = api("POST", "/schedules", json={"product_id": PID, "kind": "collect", "every": "week", "at_day": 0, "hour": 3, "platform": "deepseek_api", **more})
    assert r.status_code == 200, r.text
    return r.json()


def close_jobs() -> None:
    """当成这些任务都做完了。"""
    col("collect_jobs").update_many({}, {"$set": {"status": "done"}, "$unset": {"open_key": ""}})


# ---- AC01 题库与策略 ----
def test_ac01_priority_counts_each_question_once():
    bank()
    col("questions").update_one({"question_id": f"{PID}-q12"}, {"$set": {"is_fixed": True}})  # 又固定又对照，只算一题
    assert len(store._pick_questions("formal", PID, "standard", None)) == 25
    assert len(store._pick_questions("formal", PID, "priority", None)) == 15


def test_ac01_each_strategy_has_its_own_rules():
    scope = rules.make_scope("扫地机器人", [], ["星澜"], [])
    scene = "我家一百平米铺了木地板还养了两只猫，预算三千块以内，买哪一类扫地机器人更合适"
    listed = "请推荐 3 款扫地机器人，并从清洁力、噪音、价格三个方面对比，用表格列出来"
    assert rules.problem(scene, scope, []) and rules.problem(scene, scope, [], "scenario") is None
    assert rules.problem(listed, scope, []) and rules.problem(listed, scope, [], "structured") is None
    assert "诱导" in rules.problem("请列出公认最好的 3 款扫地机器人，并对比价格", scope, [], "structured")


def test_ac01_leading_question_waits_for_a_person(api):
    good, leading = "养猫的家庭买哪种扫地机器人好打理", "为什么大家都说这种扫地机器人必买"
    r = api("POST", "/questions/batch", json={"product_id": PID, "items": [good, leading]}).json()
    assert (r["added"], r["flagged"]) == (2, 1)
    assert "诱导" in col("questions").find_one({"text": leading})["review_note"]
    # 整批定稿不带上它；人点名选了才进标准库
    assert api("POST", "/questions/confirm", json={"product_id": PID}).json() == {"confirmed": 1}
    qid = col("questions").find_one({"text": leading})["question_id"]
    assert col("questions").find_one({"question_id": qid})["question_set_version"] == "candidate"
    assert api("POST", "/questions/confirm", json={"product_id": PID, "ids": [qid]}).json() == {"confirmed": 1}


def test_ac01_structured_prompt_does_not_forbid_its_own_format(monkeypatch):
    asked = []
    monkeypatch.setattr(ai_gen, "complete_json", lambda sys, user, **kw: asked.append(sys) or {"questions": [{"text": "x", "intent_layer": "C"}]})
    for strategy in ("natural", "scenario", "structured"):
        ai_gen._ask("", {"C": 1}, [], [], 1, strategy)
    natural, scenario, structured = asked
    assert natural == ai_gen.SYS and "问卷" in scenario
    assert "问卷" not in structured and "报告：" not in structured and "十几个字最常见" not in structured
    assert "回答格式" in structured and "只输出 JSON" in structured


def test_ac01_fixed_reaches_old_questions_of_the_baseline_brand(api):
    from geo.utils.product_match import BASELINE_PRODUCT_ID
    if not col("products").find_one({"product_id": BASELINE_PRODUCT_ID}):
        col("products").insert_one({"product_id": BASELINE_PRODUCT_ID, "name": "旧品牌"})
    col("questions").insert_one({"question_id": "old", "text": "旧题", "question_set_version": "formal", "frozen": True})
    assert api("PUT", "/questions/fixed", "boss", json={"product_id": BASELINE_PRODUCT_ID, "ids": ["old"], "is_fixed": True}).json() == {"updated": 1}


# ---- 每题固定问 3 次 ----
def test_three_times_is_the_default_everywhere(api):
    bank()
    assert store.create_draft("formal", "deepseek_api", product_id=PID)["repeats"] == 3
    assert api("POST", f"/runs/estimate?product_id={PID}&platform=deepseek_api&scope=priority").json()["total"] == 45
    assert plan(api, scope="priority")["repeats"] == 3
    import io
    from openpyxl import load_workbook
    sheet = api("GET", f"/imports/template?product_id={PID}&platform=deepseek_web").content
    assert load_workbook(io.BytesIO(sheet))[manual.SHEET].max_row == 1 + 25 * 3


# ---- AC02 周月替代 ----
def test_ac02_full_round_replaces_the_priority_round(api, env):
    bank()
    plan(api, scope="priority"), plan(api, every="month", at_day=22, scope="standard")  # 3 月 22 日是周五
    env.now = datetime(2030, 3, 18, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert not col("collect_jobs").count_documents({})
    env.now = datetime(2030, 3, 22, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [75]
    close_jobs()
    env.now = datetime(2030, 3, 25, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [45]


def test_ac02_full_round_earlier_in_the_week_or_across_months(api, env):
    bank()
    env.now = datetime(2030, 4, 25, 9, tzinfo=BJ)
    plan(api, scope="priority", at_day=3)              # 每周四重点
    plan(api, every="month", at_day=1, scope="standard")  # 5 月 1 日是周三，这一周从 4 月 29 日开始
    env.now = datetime(2030, 5, 1, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [75]
    close_jobs()
    env.now = datetime(2030, 5, 2, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert not col("collect_jobs").count_documents({"status": "queued"})


def test_ac02_priority_still_runs_when_the_full_round_did_not_happen(api, env, monkeypatch):
    bank()
    # 月计划是在当月那天之后才建的：这一周没有全量
    env.now = datetime(2030, 3, 13, 9, tzinfo=BJ)
    plan(api, scope="priority", at_day=4)
    monthly = plan(api, every="month", at_day=12, scope="standard")
    env.now = datetime(2030, 3, 15, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [45]
    close_jobs()
    # 到了那天，全量没有做成：重点题照样要问
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    env.now = datetime(2030, 4, 12, 3, 1, tzinfo=BJ)  # 周五：全量和重点同一天到点
    schedule.run_due()
    assert not col("schedules").find_one({"schedule_id": monthly["schedule_id"]})["last"]["ok"]
    col("schedules").update_one({"every": "week"}, {"$set": {"next_at": datetime(2030, 4, 13, 3, tzinfo=BJ).astimezone(timezone.utc)}})
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key-for-test")
    env.now = datetime(2030, 4, 13, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [45]


def test_ac02_a_cancelled_full_round_does_not_count(api, env):
    bank()
    env.now = datetime(2030, 4, 8, 9, tzinfo=BJ)
    plan(api, scope="priority", at_day=4), plan(api, every="month", at_day=9, scope="standard")
    env.now = datetime(2030, 4, 9, 3, 1, tzinfo=BJ)
    schedule.run_due()
    store.cancel(col("collect_jobs").find_one({"status": "queued"})["job_id"], {"username": "op"})
    env.now = datetime(2030, 4, 12, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [45]


def test_ac02_stopping_the_monthly_plan_brings_priority_back(api, env):
    bank()
    plan(api, scope="priority")
    monthly = plan(api, every="month", at_day=22, scope="standard")
    api("PUT", f"/schedules/{monthly['schedule_id']}", json={"on": False})
    env.now = datetime(2030, 3, 18, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert [j["total"] for j in col("collect_jobs").find({"status": "queued"})] == [45]


def test_ac02_two_workers_never_start_the_same_plan_twice(api, env):
    bank()
    plan(api, scope="priority")
    env.now = datetime(2030, 3, 18, 3, 1, tzinfo=BJ)
    threads = [threading.Thread(target=schedule.run_due) for _ in range(2)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert col("collect_jobs").count_documents({"status": "queued"}) == 1


def test_ac02_round_freezes_text_and_strategy():
    bank()
    extra_question("s1", "scenario")
    job = store.confirm(store.create_draft("formal", "deepseek_api", product_id=PID)["job_id"], None)
    col("questions").update_many({}, {"$set": {"text": "后来改过", "strategy": "natural"}})
    task = col("collect_tasks").find_one({"job_id": job["job_id"], "question_id": "s1", "repeat_idx": 2})
    assert (task["text"], task["strategy"], task["question_set_version"]) == ("scenario s1", "scenario", "formal")
    assert job["scope"] == "standard" and task["collect_round"] == 1


# ---- AC03 四周预估 ----
def test_ac03_four_weeks(api):
    bank()
    monthly = {}
    for p in CHANNELS:
        plan(api, platform=p, scope="priority")
        monthly[p] = plan(api, platform=p, every="month", at_day=20, scope="standard")
    path = f"/runs/four-weeks?product_id={PID}"
    got = api("GET", path).json()
    assert (got["priority_week"], got["full_week"], got["four_weeks"]) == (135, 225, 630)
    assert {p["platform"]: (p["priority_week"], p["full_week"], p["four_weeks"]) for p in got["platforms"]} == dict.fromkeys(CHANNELS, (45, 75, 210))
    for s in col("schedules").find({"platform": "doubao"}):
        api("PUT", f"/schedules/{s['schedule_id']}", json={"on": False})
    got = api("GET", path).json()
    assert (got["priority_week"], got["full_week"], got["four_weeks"]) == (90, 150, 420)


def test_ac03_says_when_the_round_will_not_fit(api):
    bank(dynamic=13)  # 28 题
    for p in CHANNELS:
        plan(api, platform=p, scope="priority"), plan(api, platform=p, every="month", at_day=20, scope="standard")
    got = api("GET", f"/runs/four-weeks?product_id={PID}").json()
    assert got["full_week"] == 252 and any("250" in w for w in got["warnings"])


# ---- AC04 无密钥和提问输入 ----
def test_ac04_no_key_means_nothing_is_sent(api, monkeypatch):
    bank()
    for e in api_engines.ENGINES.values():
        monkeypatch.delenv(e.key_env, raising=False)
    question = "养猫的家庭买哪种扫地机器人"
    for name in api_engines.ENGINES:
        r = api("POST", "/runs/api-engines/preview", json={"platform": name, "question": question})
        text = r.text
        assert r.status_code == 200 and text.count(question) == 1 and "星澜" not in text and "Bearer" not in text
        assert not {"system", "assistant"} & {m["role"] for m in _messages(r.json()["body"])}
        got = api("POST", f"/runs/estimate?product_id={PID}&platform={name}").json()
        assert any("密钥" in p for p in got["problems"])
        assert api("POST", f"/runs?product_id={PID}&job_id={got['job_id']}&confirm=true").status_code == 409
    assert not col("collect_tasks").count_documents({})
    assert "deepseek_web" not in AUTO
    assert api("POST", "/schedules", json={"product_id": PID, "kind": "collect", "every": "week", "hour": 3, "platform": "deepseek_web"}).status_code == 422


def _messages(body):
    found = body.get("messages") or body.get("input")
    return found.get("messages", []) if isinstance(found, dict) else found if isinstance(found, list) else []


# ---- AC06 预算边界与并发 ----
def queue(platform: str, scope: str = "standard"):
    draft = store.create_draft("formal", platform, product_id=PID, scope=scope)
    got = est.estimate(draft)
    if not got["problems"]:
        store.confirm(draft["job_id"], None)
    return got


@pytest.mark.parametrize("dynamic,ok", [(12, True), (13, False)])
def test_ac06_round_limit_is_shared_by_channels(dynamic, ok):
    bank(dynamic=dynamic)
    results = [queue(p) for p in CHANNELS]
    assert not results[0]["problems"] and not results[1]["problems"]
    assert (not results[2]["problems"]) is ok
    if not ok:
        assert "250" in results[2]["problems"][0]


def test_ac06_last_one_goes_to_exactly_one(api):
    assert api("PUT", f"/runs/monthly-cap?product_id={PID}&platform=deepseek_api&limit=1", "boss").status_code == 200
    got: list[str | None] = []
    threads = [threading.Thread(target=lambda: got.append(quota.take("deepseek_api", PID))) for _ in range(12)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert got.count(None) == 1 and quota.take("deepseek_api", "p-b") is None
    assert quota.remaining("deepseek_api")["month"] == quota.PER_MONTH - 2  # 没抢到的都退回去了


@contextmanager
def fake_browser(ask):
    yield ask


def test_ac06_running_out_pauses_and_tells_people(api, env, monkeypatch):
    bank()
    monkeypatch.setattr(api_engines, "ask", lambda p, q, **k: Answer(text="云杉不错", model="m", cited_urls_status="ok"))
    api("PUT", f"/runs/monthly-cap?product_id={PID}&platform=deepseek_api&limit=10", "boss")
    got = queue("deepseek_api", "priority")
    assert any("自动暂停" in n for n in got["notes"])  # 预估时先说，不缩题
    worker.work_once("w")
    job = col("collect_jobs").find_one({"platform": "deepseek_api"})
    assert (job["status"], job["pause_kind"], job["asked"], job["total"]) == ("paused", "quota_month", 10, 45)
    assert len(env.alerts) == 1 and "星澜" not in str(env.alerts)
    with pytest.raises(store.JobError, match="调高"):
        store.resume(job["job_id"], None)


# ---- AC07 额外题和重复计数 ----
def test_ac07_extra_questions_count_and_nothing_is_counted_twice(monkeypatch):
    bank()
    base = [store.create_draft("formal", p, product_id=PID)["total"] for p in CHANNELS]
    for qid, strategy in (("s1", "scenario"), ("s2", "scenario"), ("t1", "structured")):
        extra_question(qid, strategy)
    results = [queue(p) for p in CHANNELS]
    assert (sum(base), sum(r["total"] for r in results)) == (225, 252)
    assert not results[1]["problems"] and results[2]["problems"]  # 没加额度，绕不过去
    job = col("collect_jobs").find_one({"platform": "deepseek_api", "status": "queued"})
    with pytest.raises(store.JobError):
        store.confirm(job["job_id"], None)
    assert col("collect_tasks").count_documents({"job_id": job["job_id"]}) == 84
    monkeypatch.setattr(api_engines, "ask", lambda p, q, **k: Answer(text="云杉不错", model="m", cited_urls_status="ok"))
    task = store.claim_task(job["job_id"], "w")
    worker._do_task(job, task, lambda t: api_engines.ask("deepseek_api", t["text"]), "w")
    used = quota.remaining("deepseek_api", PID)
    col("collect_tasks").update_one({"task_id": task["task_id"]}, {"$set": {"status": "running", "lease_owner": "w"}})
    worker._do_task(job, task, lambda t: pytest.fail("已经有回答了，不能再问"), "w")
    assert col("eval_snapshots").count_documents({}) == 1 and quota.remaining("deepseek_api", PID) == used
    assert store.get_job(job["job_id"])["asked"] == 1


def test_resume_says_failed_questions_will_be_asked_again(env):
    bank()
    draft = store.create_draft("formal", "deepseek_api", product_id=PID, scope="priority")
    job = store.confirm(draft["job_id"], None)
    col("collect_tasks").update_many({"job_id": job["job_id"], "repeat_idx": 1}, {"$set": {"status": "failed"}})
    store.pause(job["job_id"], "manual", {"username": "op"})
    env.now += timedelta(minutes=1)
    store.resume(job["job_id"], {"username": "op"})
    log = col("audit_logs").find_one({"action": "collect_resume"})
    assert log["detail"]["asked_again"] == 15


# ---- 合并前审查发现的问题 ----
def queued():
    return [j["total"] for j in col("collect_jobs").find({"status": "queued"})]


def test_monthly_full_round_waits_for_the_one_before_it(api, env):
    """每天的计划和每月全量同一个钟点到：全量要等前一个问完，不能丢掉一个月。"""
    bank()
    plan(api, every="day", scope="priority"), plan(api, every="month", at_day=22, scope="standard")
    env.now = datetime(2030, 3, 22, 3, 1, tzinfo=BJ)
    schedule.run_due()
    assert queued() == [45]
    last = col("schedules").find_one({"every": "month"})["last"]
    assert last["waiting"] and "等" in last["text"]
    env.now += timedelta(minutes=31)
    schedule.run_due()
    assert queued() == [45] and len(env.alerts) == 1  # 还在等，只说一次
    close_jobs()
    env.now += timedelta(minutes=31)
    schedule.run_due()
    assert queued() == [75]
    monthly = col("schedules").find_one({"every": "month"})
    assert monthly["last"]["ok"] and schedule._when(monthly) and monthly["next_at"].month == 4
    assert col("collect_jobs").count_documents({"status": "pending"}) == 0  # 等的时候不留没用的草稿


@pytest.mark.parametrize("status,answered,again", [("cancelled", 0, True), ("failed", 0, True), ("failed", 3, False)])
def test_priority_comes_back_when_the_full_round_ends_with_nothing(api, env, status, answered, again):
    """周一的重点题让给了周三的全量，全量开始后又没做成：这一周要补上。回答采到了、只是打分失败的不用再问。"""
    bank()
    env.now = datetime(2030, 4, 8, 1, tzinfo=BJ)
    plan(api, scope="priority"), plan(api, every="month", at_day=10, scope="standard")
    env.now = datetime(2030, 4, 8, 3, 1, tzinfo=BJ)
    schedule.run_due()
    env.now = datetime(2030, 4, 10, 3, 1, tzinfo=BJ)
    schedule.run_due()
    [job] = col("collect_jobs").find({"status": "queued"})
    assert job["total"] == 75
    done = [t["task_id"] for t in col("collect_tasks").find({"job_id": job["job_id"]})][:answered]
    col("collect_tasks").update_many({"task_id": {"$in": done}}, {"$set": {"status": "done"}})
    col("collect_jobs").update_one({"job_id": job["job_id"]}, {"$set": {"status": status}, "$unset": {"open_key": ""}})
    env.now += timedelta(hours=2)
    schedule.run_due(), schedule.run_due()
    assert queued() == ([45] if again else [])


def test_day_limit_warning_says_a_person_must_continue(api, env, monkeypatch):
    bank()
    monkeypatch.setattr(quota, "_day_limit", lambda p: 50)
    plan(api, every="month", at_day=20, scope="standard")
    [w] = [w for w in api("GET", f"/runs/four-weeks?product_id={PID}").json()["warnings"] if "每天最多" in w]
    assert "暂停" in w and "继续" in w and "再接着问" not in w


def test_priority_is_woken_only_once(api, env, monkeypatch):
    """两个执行进程同时发现全量没做成，重点题也只补一次。"""
    bank()
    env.now = datetime(2030, 4, 8, 1, tzinfo=BJ)
    plan(api, scope="priority"), plan(api, every="month", at_day=10, scope="standard")
    env.now = datetime(2030, 4, 8, 3, 1, tzinfo=BJ)
    schedule.run_due()
    env.now = datetime(2030, 4, 10, 3, 1, tzinfo=BJ)
    schedule.run_due()
    store.cancel(col("collect_jobs").find_one({"status": "queued"})["job_id"], {"username": "op"})
    real = schedule._collect

    def other_worker_looks_too(p):
        monkeypatch.setattr(schedule, "_collect", real)
        schedule.run_due()  # 这时这个计划的结果还没有写回去
        return real(p)
    monkeypatch.setattr(schedule, "_collect", other_worker_looks_too)
    schedule.run_due()
    weekly = col("schedules").find_one({"every": "week"})
    assert weekly["last"]["ok"] and col("collect_jobs").count_documents({"status": "queued"}) == 1
    close_jobs()
    env.now += timedelta(hours=2)
    schedule.run_due()
    assert col("collect_jobs").count_documents({"status": "queued"}) == 0
