"""自己转：定时计划、采集机。时间可以拨动，浏览器是假的，品牌是虚构的。"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo import alerts, notify
from geo.auth import sessions
from geo.auth.passwords import hash_password
from geo.collector import doubao, remote as machine_loop
from geo.collector.answers import Answer, CollectError
from geo.db import col
from geo.jobs import machines, quota, schedule, store, worker
from geo.jobs.estimate import estimate
from geo.report import generator, period

PID = "p-auto"
NOW = datetime(2030, 3, 13, 1, 0, tzinfo=timezone.utc)  # 星期三，北京时间 9 点
BJ = quota.BEIJING


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    col("products").insert_many([{"product_id": PID, "name": "星澜"}, {"product_id": "p-b", "name": "青禾"}])
    for i in (1, 2):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal", "frozen": True, "product_id": PID, "intent_layer": "A"})
    for name, role, products in (("boss", "admin", []), ("op", "operator", [PID]), ("ed", "editor", [PID]), ("other", "operator", ["p-b"])):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": products, "password_hash": hash_password("pw")})
    st = SimpleNamespace(now=NOW, sent=[], alerts=[], pipeline=[])
    for mod in (store, quota, schedule, machines):
        monkeypatch.setattr(mod, "_now", lambda: st.now)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(store, "send_alert", lambda *a: st.alerts.append(a) or True)
    monkeypatch.setattr(schedule, "send_alert", lambda *a: st.alerts.append(a) or True)
    monkeypatch.setattr(notify, "send", lambda *a: st.sent.append(a) or True)
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", lambda *a, **k: st.pipeline.append(k))
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(doubao, "SCREENSHOT_DIR", tmp_path / "shots")
    monkeypatch.setattr(doubao, "has_browser", lambda: False)  # 服务器上没有浏览器
    monkeypatch.setattr(doubao, "_human_pause", lambda lo, hi: None)
    return st


@pytest.fixture
def api():
    with TestClient(app) as c:
        def call(method, path, user="op", key=None, **kw):
            token = key or sessions.create_session(col("users").find_one({"username": user}))
            return c.request(method, "/api" + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        yield call


# ---- 定时计划 ----

@pytest.mark.parametrize("every,hour,day,want", [
    ("day", 10, 0, "2030-03-13 10"), ("day", 9, 0, "2030-03-14 09"), ("week", 8, 0, "2030-03-18 08"), ("week", 10, 2, "2030-03-13 10"),
    ("week", 9, 2, "2030-03-20 09"), ("month", 8, 28, "2030-03-28 08"), ("month", 8, 1, "2030-04-01 08")])
def test_next_time_is_in_beijing(every, hour, day, want):
    assert schedule.next_time(every, hour, day, NOW).astimezone(BJ).strftime("%Y-%m-%d %H") == want


def test_month_plan_crosses_the_year():
    at = datetime(2030, 12, 20, tzinfo=timezone.utc)
    assert schedule.next_time("month", 8, 5, at).astimezone(BJ).strftime("%Y-%m-%d") == "2031-01-05"


def plan(api, **more):
    return api("POST", "/schedules", json={"product_id": PID, "kind": "collect", "every": "week", "at_day": 0, "hour": 3, "platform": "deepseek_api", "repeats": 2, **more})


def test_plan_starts_a_round_once_even_with_two_workers(api, env):
    r = plan(api).json()
    assert r["when"] == "每周周一 3 点" and r["on"]
    assert schedule.run_due() == 0
    env.now = NOW + timedelta(days=5)
    assert schedule.run_due() == 1 and schedule.run_due() == 0
    [job] = col("collect_jobs").find({"status": "queued"})
    assert (job["total"], job["confirmed_by"]) == (4, "定时计划")
    [p] = api("GET", f"/schedules?product_id={PID}&kind=collect").json()["plans"]
    assert p["last"]["ok"] and "第 1 轮" in p["last"]["text"] and p["next_at"] > str(env.now)[:10]


def test_missed_while_down_is_made_up_only_once(api, env):
    plan(api, every="day")
    env.now = NOW + timedelta(days=4)
    assert schedule.run_due() == 1 and schedule.run_due() == 0


def test_plan_that_cannot_start_says_why_and_tells_people(api, env, monkeypatch):
    plan(api)
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    env.now = NOW + timedelta(days=5)
    schedule.run_due()
    [p] = api("GET", f"/schedules?product_id={PID}&kind=collect").json()["plans"]
    assert not p["last"]["ok"] and "接口密钥" in p["last"]["text"] and p["on"]
    assert env.alerts and "星澜" not in str(env.alerts) and not list(col("collect_jobs").find({"status": "queued"}))


def test_off_deleted_and_gone_brand_do_not_run(api, env):
    sid = plan(api).json()["schedule_id"]
    api("PUT", f"/schedules/{sid}", json={"on": False})
    env.now = NOW + timedelta(days=20)
    assert schedule.run_due() == 0
    r = api("PUT", f"/schedules/{sid}", json={"on": True}).json()
    assert schedule.run_due() == 0 and r["next_at"] > str(env.now)[:10]  # 关着时错过的不补
    env.now += timedelta(days=8)
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": env.now}})
    assert schedule.run_due() == 0
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": None}})
    api("DELETE", f"/schedules/{sid}")
    env.now += timedelta(days=8)
    assert schedule.run_due() == 0 and api("GET", f"/schedules?product_id={PID}&kind=collect").json()["plans"] == []


def test_who_can_plan_and_what_is_refused(api):
    assert plan(api, at_day=9).status_code == 422 and plan(api, every="month", at_day=31).status_code == 422
    assert plan(api, platform="kimi_web").status_code == 422
    sid = plan(api).json()["schedule_id"]
    assert plan(api).status_code == 409  # 同一个平台只有一个
    assert api("POST", "/schedules", "ed", json={"product_id": PID, "kind": "report", "every": "week", "hour": 8}).status_code == 403
    assert api("PUT", f"/schedules/{sid}", "other", json={"on": False}).status_code == 403


def test_weekly_plan_makes_last_weeks_draft(api, env):
    env.now = datetime(2026, 3, 11, 1, 0, tzinfo=timezone.utc)  # 出报告不接受还没到的日子，所以用过去的时间
    assert api("POST", "/schedules", json={"product_id": PID, "kind": "report", "every": "week", "at_day": 0, "hour": 8}).status_code == 200
    env.now = datetime(2026, 3, 16, 0, 5, tzinfo=timezone.utc)
    schedule.run_due()
    [r] = col("report_runs").find({})
    assert r["period"] == {"kind": "week", "first": "2026-03-09", "last": "2026-03-15"} and r["review"]["status"] == "draft"
    assert ("report_ready" in str(env.sent)) and "星澜" not in str(env.sent)


def test_due_tasks_are_told_once_a_day(env):
    col("tasks").insert_many([{"task_id": str(i), "product_id": p, "status": s, "due": d} for i, (p, s, d) in enumerate(
        [(PID, "todo", "2030-03-13"), (PID, "doing", "2030-03-01"), (PID, "done", "2030-03-01"), ("p-gone", "todo", "2030-03-01"), (PID, "todo", None)])])
    env.now = NOW - timedelta(hours=1)
    schedule.run_due()
    assert env.sent == []
    env.now = NOW
    schedule.run_due(), schedule.run_due()
    assert len(env.sent) == 1 and "2 件" in env.sent[0][1] and "1 件" in env.sent[0][2]


def test_timer_error_does_not_stop_the_worker(monkeypatch):
    monkeypatch.setattr(schedule, "run_due", lambda: 1 / 0)
    monkeypatch.setattr(schedule, "_looked", -1e9)
    schedule.tick()


# ---- 采集机 ----

@pytest.fixture
def helper(api, env, tmp_path):
    """一台假的采集机：能登录、能回答，都可以改。go() 做到没活为止。"""
    made = api("POST", "/machines", "boss", json={"name": "前台那台"}).json()
    st = SimpleNamespace(id=made["machine_id"], key=made["token"], opened=0, closed=0, asked=[], login=None, answer=lambda q: f"推荐星澜，{q}", waits=[])

    @contextmanager
    def session():
        if st.login:
            raise st.login
        st.opened += 1

        def ask(task):
            task["sent_at"] = machine_loop.time.monotonic()
            st.asked.append((env.now, task["text"]))
            shot = tmp_path / "s.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\nxx")
            return Answer(st.answer(task["text"]), "m", ["https://a.example.com/1", "javascript:alert(1)"], usage={"captcha": 1}, screenshot_path=str(shot))
        try:
            yield ask
        finally:
            st.closed += 1

    def post(path, body):
        r = api("POST", f"/machine/{path}", key=st.key, json=body)
        if r.status_code >= 400:
            raise machine_loop.Refused(r.text)
        return r.json()

    def sleep(s):
        st.waits.append(s)
        env.now += timedelta(seconds=s)
        if s == machine_loop.IDLE_S:
            st.idle = True

    def go():
        st.idle = False
        machine_loop.work(st.post, sessions={"doubao": session}, sleep=sleep, stop=lambda: st.idle)
    st.post, st.go = post, go
    st.swap = lambda p: setattr(st, "post", p)
    return st


def job(repeats=1):
    j = store.create_draft("formal", "doubao", product_id=PID, repeats=repeats)
    store.confirm(j["job_id"], {"username": "op"})
    return j["job_id"]


def test_estimate_knows_about_the_machine(env, api):
    draft = store.create_draft("formal", "doubao", product_id=PID, repeats=1)
    assert "登记一台采集机" in str(estimate(draft)["problems"])
    api("POST", "/machines", "boss", json={"name": "甲"})
    e = estimate(draft)
    assert e["problems"] == [] and "没有连上" in str(e["notes"])


def test_page_knows_which_platforms_work(api, monkeypatch):
    def why():
        return {p["id"]: p["why"] for p in api("GET", "/runs/platforms").json()}
    assert why()["doubao"] == "没有采集机" and why()["deepseek_api"] == "" and why()["kimi_api"] == "没有填密钥"
    api("POST", "/machines", "boss", json={"name": "甲"})
    assert why()["doubao"] == ""
    assert api("GET", "/runs/platforms", "ed").status_code == 403


def test_machine_asks_and_the_server_scores(helper, env):
    jid = job(repeats=2)
    assert worker.work_once("w1") is False  # 执行进程不自己开浏览器
    helper.go()
    assert (helper.opened, helper.closed, len(helper.asked)) == (1, 1, 4)
    gaps = [(b[0] - a[0]).total_seconds() for a, b in zip(helper.asked, helper.asked[1:])]
    assert min(gaps) >= 19.9  # 服务器守着间隔
    snaps = list(col("eval_snapshots").find({}))
    assert len(snaps) == 4 and all(s["cited_urls"] == ["https://a.example.com/1"] and s["screenshot_path"].endswith(".png") for s in snaps)
    assert quota.remaining("doubao")["day"] == 96
    worker.work_once("w1")
    assert store.get_job(jid)["status"] == "done" and store.get_job(jid)["log"]["captcha"] == 4 and len(env.pipeline) == 1


def test_not_logged_in_stops_and_calls_people(helper, env):
    helper.login = CollectError("login_required", pause="login")
    jid = job()
    helper.go()
    assert store.get_job(jid)["pause_kind"] == "login" and env.alerts and quota.remaining("doubao")["day"] == 100
    helper.login = None
    store.resume(jid, None)
    helper.go()
    assert len(col("eval_snapshots").distinct("question_id")) == 2


def test_captcha_pauses_the_job_instead_of_going_on(helper):
    def answer(q):
        raise CollectError("captcha_unresolved_skipped", pause="captcha", usage={"captcha": 1})
    helper.answer = answer
    jid = job()
    helper.go()
    assert store.get_job(jid)["pause_kind"] == "captcha" and len(helper.asked) == 1


def test_daily_limit_holds_for_the_machine(helper, monkeypatch):
    monkeypatch.setattr(quota, "WEB_PER_DAY", 1)
    jid = job()
    helper.go()
    assert len(helper.asked) == 1 and store.get_job(jid)["pause_kind"] == "quota_day"


def test_restarted_machine_asks_the_lost_one_again(helper, env):
    job()
    first = {"run": "aaaaaaaa", "ready": ["doubao"]}
    task = helper.post("poll", first)["task"]
    env.now += timedelta(minutes=1)
    assert helper.post("poll", {"run": "bbbbbbbb", "ready": ["doubao"]})["state"] == "idle"  # 浏览器还算在上一个名下
    env.now += store.LEASE + timedelta(seconds=1)
    again = helper.post("poll", {"run": "bbbbbbbb", "ready": ["doubao"]})["task"]
    assert again["task_id"] == task["task_id"]
    late = {"run": "aaaaaaaa", "task_id": task["task_id"], "text": "晚到的"}
    assert helper.post("result", late) == {"ok": False} and not list(col("eval_snapshots").find({}))


def test_lost_reply_does_not_leave_a_question_hanging(helper):
    jid = job()
    me = {"run": "aaaaaaaa", "ready": ["doubao"]}
    assert helper.post("poll", me)["state"] == "ask"
    helper.post("poll", me)  # 上一次的回话没有收到，又来领
    assert col("collect_tasks").count_documents({"job_id": jid, "status": "running"}) == 0
    assert col("collect_tasks").count_documents({"job_id": jid, "status": "queued"}) == 2


def test_brand_deleted_while_asking_does_not_stop_the_machine(helper):
    job()
    task = helper.post("poll", {"run": "aaaaaaaa", "ready": ["doubao"]})["task"]
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": store._now()}})
    assert helper.post("result", {"run": "aaaaaaaa", "task_id": task["task_id"], "text": "推荐星澜"}) == {"ok": False}
    assert helper.post("poll", {"run": "aaaaaaaa", "ready": ["doubao"]})["state"] == "idle"


def test_one_rejected_answer_does_not_end_the_loop(helper):
    job()
    real, said = helper.post, []

    def post(path, body):
        if path == "result" and not said:
            said.append(body)
            raise machine_loop.Rejected("服务器没有接受（422）")
        return real(path, body)
    helper.swap(post)
    helper.go()
    assert len(helper.asked) == 3 and len(list(col("eval_snapshots").find({}))) == 2


def test_too_long_answer_counts_as_not_asked(helper):
    helper.answer = lambda q: "长" * (machine_loop.MAX_TEXT + 1)
    jid = job()
    helper.go()
    assert not list(col("eval_snapshots").find({})) and store.get_job(jid)["status"] != "done"


def test_only_a_wrong_key_ends_the_loop(monkeypatch):
    code = iter([401, 404])
    real = machine_loop.httpx.Client
    monkeypatch.setattr(machine_loop.httpx, "Client", lambda **kw: real(base_url=kw["base_url"], transport=machine_loop.httpx.MockTransport(
        lambda r: machine_loop.httpx.Response(next(code), json={}))))
    post = machine_loop.connect("http://127.0.0.1:1", "k")
    with pytest.raises(machine_loop.Refused):
        post("poll", {})
    with pytest.raises(machine_loop.Rejected):
        post("result", {})


def test_other_machine_cannot_stop_this_one(helper, api):
    jid = job()
    helper.post("poll", {"run": "aaaaaaaa", "ready": []})
    other = api("POST", "/machines", "boss", json={"name": "乙"}).json()["token"]
    body = {"run": "bbbbbbbb", "job_id": jid, "kind": "login"}
    assert api("POST", "/machine/stuck", key=other, json=body).status_code == 200
    assert store.get_job(jid)["status"] in store.ACTIVE
    helper.post("stuck", {**body, "run": "aaaaaaaa"})
    assert store.get_job(jid)["status"] == "paused"


def test_answer_is_not_read_before_the_key(api):
    r = api("POST", "/machine/result", key="wrong", content=b"{not json")
    assert r.status_code == 401


def test_key_opens_only_the_machine_door(helper, api):
    assert api("GET", f"/questions?product_id={PID}", key=helper.key).status_code == 401
    assert api("POST", "/machine/poll", "boss", json={"run": "aaaaaaaa"}).status_code == 401  # 登录的账号也不行
    assert api("POST", "/machines", "op", json={"name": "x"}).status_code == 403
    assert helper.key not in str(list(col("machines").find({}))) + str(list(col("audit_logs").find({})))
    assert "token" not in api("GET", "/machines", "boss").text
    assert api("POST", f"/machines/{helper.id}/stop", "boss").status_code == 200
    with pytest.raises(machine_loop.Refused):
        helper.post("poll", {"run": "aaaaaaaa"})


def test_only_a_real_picture_is_kept(helper):
    job()
    task = helper.post("poll", {"run": "aaaaaaaa", "ready": ["doubao"]})["task"]
    helper.post("result", {"run": "aaaaaaaa", "task_id": task["task_id"], "text": "推荐星澜", "shot": base64.b64encode(b"<script>").decode()})
    assert col("eval_snapshots").find_one({})["screenshot_path"] is None


def test_machine_needs_https():
    with pytest.raises(machine_loop.Refused, match="https"):
        machine_loop.connect("http://example.com", "k")
    machine_loop.connect("http://127.0.0.1:8080", "k")


def test_offline_browser_code_never_touches_the_database(monkeypatch):
    monkeypatch.setattr(doubao, "OFFLINE", True)
    monkeypatch.setattr(doubao, "col", lambda name: pytest.fail("采集机上没有数据库"))
    monkeypatch.setattr(quota, "mark_sent", lambda *a, **k: pytest.fail("次数由服务器记"))
    for name in ("_reset_conversation", "_screenshot"):
        monkeypatch.setattr(doubao, name, lambda *a: None)
    monkeypatch.setattr(doubao, "_send_question", lambda p, t: None)
    monkeypatch.setattr(doubao, "_extract_answer", lambda p, u: "推荐星澜这一款，适合新手。")
    monkeypatch.setattr(doubao, "_extract_cited", lambda p: [])
    doubao._save_session(None)
    doubao._pump(None)
    task = {"text": "问", "question_id": "q1", "collect_round": 1}
    assert doubao._ask(None, task).text and "sent_at" in task


def test_priority_and_monthly_schedule(api, env):
    for i in range(3, 26):
        col("questions").insert_one({"question_id": f"q{i}", "text": f"问{i}", "product_id": PID,
                                    "frozen": True, "question_set_version": "formal", "is_control": 12 <= i <= 15})
    result = api("PUT", "/questions/fixed", json={"product_id": PID, "ids": [f"q{i}" for i in range(1, 12)], "is_fixed": True})
    assert result.json()["updated"] == 11
    assert len(store._pick_questions("formal", PID, "priority", None)) == 15
    assert plan(api, scope="priority", repeats=3).status_code == 200
    assert plan(api, every="month", at_day=20, repeats=3).status_code == 200
    assert plan(api, every="month", at_day=21).status_code == 409
    env.now = NOW + timedelta(days=5)
    assert schedule.run_due() == 1
    assert not col("collect_jobs").count_documents({})
    env.now += timedelta(days=2)
    assert schedule.run_due() == 1
    assert col("collect_jobs").find_one({"status": "queued"})["total"] == 75


def test_priority_month_boundary_and_pause(api, env):
    plan(api, scope="priority", repeats=3)
    result = plan(api, every="month", at_day=1, repeats=3)
    p = col("schedules").find_one({"every": "week"})
    p["next_at"] = datetime(2030, 4, 29, 3, tzinfo=BJ)
    assert schedule._monthly_replaces(p)
    api("PUT", "/schedules/" + result.json()["schedule_id"], json={"on": False})
    assert not schedule._monthly_replaces(p)
