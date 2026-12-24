"""日周月报、分享链接、操作日志、通知。品牌和数据都是虚构的。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo import alerts, notify
from geo.auth import sessions
from geo.db import col
from geo.report import generator, period
from geo.utils.audit_names import NAMES, PREFIXES
from geo.utils.soft_delete import audit
from bson import ObjectId

from tests.test_insights import PID, library  # noqa: F401  # library 是自动用的准备数据
from tests.test_insights import put as put_answer

ROOT = Path(__file__).resolve().parents[1]
TODAY = datetime.now(period.BEIJING).date()


@pytest.fixture(autouse=True)
def report_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)


@pytest.fixture
def api():
    with TestClient(app) as c:
        def call(method, path, user="op", **kw):
            head = {"Authorization": f"Bearer {sessions.create_session(col('users').find_one({'username': user}))}"} if user else {}
            return c.request(method, "/api" + path, headers=head, **kw)
        yield call


def make(api, user="op", **more):
    return api("POST", "/reports/period", user, json={"product_id": PID, "kind": "week", "day": TODAY.isoformat(), **more})


def approve(run_id):
    col("report_runs").update_one({"run_id": run_id}, {"$set": {"review.status": "approved"}})


def page(api, run_id, user="op"):
    return api("GET", f"/reports/{run_id}/view", user).text


# ---- 日周月报 ----

def test_periods_are_whole_weeks_and_months():
    assert period.span("week", date(2026, 12, 23)) == (date(2026, 12, 21), date(2026, 12, 27))
    assert period.span("month", date(2026, 12, 23)) == (date(2026, 12, 1), date(2026, 12, 31))
    assert period.span("month", date(2027, 2, 3))[1] == date(2027, 2, 28)
    assert period.day_text(date(2026, 12, 28), date(2027, 1, 3)) == "2026年12月28日至1月3日"
    start, end = period._bounds(date(2026, 12, 21), date(2026, 12, 21))
    assert start == datetime(2026, 12, 20, 16, tzinfo=timezone.utc) and end - start == timedelta(days=1)


def put(qid, text, *, no, repeat, at, **score):
    sid = put_answer(qid, text, no=no, repeat=repeat, **score)
    col("eval_snapshots").update_one({"_id": ObjectId(sid)}, {"$set": {"collected_at": at}})


def rounds(before, after, n=20):
    """第一轮在上个月，第二轮在今天。各 n 条，前 before / after 条提到。"""
    old, now = datetime.now(timezone.utc) - timedelta(days=40), datetime.now(timezone.utc)
    for r, at, hits in ((1, old, before), (2, now, after)):
        for i in range(n):
            put("q1", "星澜" if i < hits else "云杉", no=r, repeat=i + 1, at=at, **({"rank": 1, "category": "first"} if i < hits else {}))


@pytest.mark.parametrize("before,after,change", [(0, 16, "up"), (16, 0, "down"), (9, 11, "flat")])
def test_change_needs_ranges_that_do_not_overlap(before, after, change):
    rounds(before, after)
    [r] = period.facts_of(PID, *period.span("day", TODAY))["rates"]
    assert r["change"] == change and r["now"]["k"] == after and r["was"]["k"] == before


def test_only_questions_asked_both_times_are_compared():
    rounds(0, 0)
    for i in range(20):  # 这一轮多问了一题，全提到了，不能算成变高
        put("q2", "星澜", rank=1, category="first", no=2, repeat=i + 1, at=datetime.now(timezone.utc))
    [r] = period.facts_of(PID, *period.span("day", TODAY))["rates"]
    assert r["change"] == "flat" and r["common"]["n"] == 20 and r["now"]["n"] == 40


def test_nothing_measured_is_said_plainly(api):
    run = make(api, note="<b>本周</b>补资料").json()["run_id"]
    text = page(api, run)
    assert "没有重新问 AI" in text and "0%" not in text.split("</style>")[1] and "&lt;b&gt;本周" in text


def test_client_sees_a_period_report_only_after_review(api):
    run = make(api).json()["run_id"]
    assert api("GET", f"/reports/period?product_id={PID}", "kehu").json() == [] and api("GET", f"/reports/{run}/view", "kehu").status_code == 404
    approve(run)
    [row] = api("GET", f"/reports/period?product_id={PID}", "kehu").json()
    assert row["run_id"] == run and "created_by" not in row and "review" not in row
    assert api("GET", f"/reports/{run}/view", "kehu").status_code == 200
    assert api("GET", f"/reports?product_id={PID}", "kehu").json() == [] == api("GET", f"/reports?product_id={PID}").json()  # 不混进诊断报告


def test_who_can_make_a_period_report(api):
    assert make(api, "ed").status_code == 403 and make(api, "other").status_code == 403
    assert make(api, day=(TODAY + timedelta(days=40)).isoformat()).status_code == 422
    col("tasks").insert_one({"task_id": "t", "product_id": PID, "title": "补保修资料", "status": "todo", "due": TODAY.isoformat()})
    start = api("GET", f"/reports/period/start?product_id={PID}&kind=week&day={TODAY}").json()
    assert start["plan"] == "补保修资料" and start["title"] == "周报"


# ---- 分享链接 ----

def share(api, run, days=7):
    return api("POST", f"/reports/{run}/shares", json={"days": days})


def test_share_link_opens_without_login_until_it_ends(api):
    run = make(api).json()["run_id"]
    assert share(api, run).status_code == 409  # 没审核的不能分享
    approve(run)
    made = share(api, run).json()
    r = api("GET", f"/share?t={made['token']}", None)
    assert r.status_code == 200 and "周报" in r.text and "default-src 'none'" in r.headers["content-security-policy"] and r.headers["cache-control"] == "no-store"
    assert made["token"] not in str(list(col("report_shares").find({}))) and made["token"] not in str(list(col("audit_logs").find({})))
    [row] = api("GET", f"/reports/{run}/shares").json()
    assert row["views"] == 1 and row["state"] == "open" and "token" not in str(row)

    col("report_runs").update_one({"run_id": run}, {"$set": {"review.status": "withdrawn"}})
    assert api("GET", f"/share?t={made['token']}", None).status_code == 404  # 报告撤回了
    approve(run)
    assert api("GET", f"/share?t={made['token']}", None).status_code == 200
    assert api("DELETE", f"/reports/shares/{made['share_id']}", "other").status_code == 403
    assert api("DELETE", f"/reports/shares/{made['share_id']}").status_code == 200
    assert api("GET", f"/share?t={made['token']}", None).status_code == 404


def test_expired_wrong_and_deleted_all_look_the_same(api):
    run = make(api).json()["run_id"]
    approve(run)
    t = share(api, run).json()["token"]
    col("report_shares").update_one({}, {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)}})
    late, wrong, empty = (api("GET", f"/share?t={x}", None) for x in (t, "wrong", ""))
    assert {late.status_code, wrong.status_code, empty.status_code} == {404} and late.text == wrong.text == empty.text
    col("report_shares").update_one({}, {"$set": {"expires_at": datetime.now(timezone.utc) + timedelta(days=1)}})
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": datetime.now(timezone.utc)}})
    assert api("GET", f"/share?t={t}", None).status_code == 404


def test_share_is_for_operators(api):
    run = make(api).json()["run_id"]
    approve(run)
    for user in ("ed", "kehu", "other"):
        assert api("POST", f"/reports/{run}/shares", user, json={"days": 7}).status_code == 403
    assert share(api, run, days=3650).status_code == 422


# ---- 操作日志 ----

def test_every_action_has_a_name():
    code = "\n".join(p.read_text(encoding="utf-8") for d in ("src", "backend") for p in (ROOT / d).rglob("*.py"))
    used = set(re.findall(r'(?:audit\(\s*|action=)"([a-z_]+)"', code)) | set(re.findall(r'apply_review\([^)]*"([a-z_]+)"\)', code))
    assert len(used) > 70 and used - set(NAMES) - {"cascade_soft_delete"} == set()
    for made in re.findall(r'(?:audit\(\s*|action=)f"([a-z_]+[:_])\{', code):
        assert made in PREFIXES


def test_history_is_for_admins_and_can_be_filtered(api):
    for i in range(55):
        audit("task_created", actor={"username": "op"}, target=f"t{i}")
    audit("publish_sent", target="pt1", detail={"platform": "zhihu"})
    boss = next(u["username"] for u in col("users").find({"role": "admin"}))
    assert api("GET", "/audit").status_code == 403
    first = api("GET", "/audit?group=任务", boss).json()
    assert first["more"] and len(first["rows"]) == 50 and first["rows"][0]["what"] == "建了任务"
    assert len(api("GET", "/audit?group=任务&page=2", boss).json()["rows"]) == 5
    [sent] = api("GET", "/audit?group=发布&user_name=系统", boss).json()["rows"]
    assert sent["who"] == "系统" and sent["what"] == "系统发出去了"
    assert api("GET", "/audit?until=2020-01-01", boss).json()["rows"] == []
    assert api("GET", "/audit?group=没有", boss).status_code == 422


# ---- 通知 ----

@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(alerts, "_post", lambda url, text: out.append((url, text)))
    monkeypatch.setattr(alerts, "_claim", lambda mark: True)
    monkeypatch.setattr(alerts.get_settings(), "alert_webhook_url", "", raising=False)
    return out


URL = "https://open.feishu.cn/open-apis/bot/v2/hook/abc-secret"


def test_group_address_is_set_on_the_page_and_never_shown(api, sent):
    boss = next(u["username"] for u in col("users").find({"role": "admin"}))
    assert api("PUT", "/settings/notify", json={}).status_code == 403
    for bad in ("http://open.feishu.cn/x", "https://127.0.0.1/x", "https://open.feishu.cn.evil.com/x", "https://evil.com/open.feishu.cn"):
        assert api("PUT", "/settings/notify", boss, json={"webhook_url": bad}).status_code == 422
    assert notify.send("round_done", "豆包第 1 轮测完了") is False and sent == []
    r = api("PUT", "/settings/notify", boss, json={"webhook_url": URL, "on": {"task_due": False}})
    assert r.json()["group"] == "飞书" and "abc-secret" not in r.text and "abc-secret" not in str(list(col("audit_logs").find({})))
    assert notify.send("round_done", "豆包第 1 轮测完了") and "【GEO 通知】一轮测完" in sent[0][1] and sent[0][0] == URL
    assert notify.send("task_due", "有 2 件到期") is False
    assert alerts.send_alert("publish_failed", "出错了") and "【GEO 告警】" in sent[1][1]  # 出毛病的也发到这个群
    assert api("POST", "/settings/notify/test", boss).json() == {"ok": True}
    assert api("PUT", "/settings/notify", boss, json={"webhook_url": ""}).json()["group"] is None


def test_drop_is_told_only_when_it_is_real(sent):
    notify.save(URL, None, {"username": "a"})
    job = {"platform": "doubao", "collect_round": 2, "question_set_version": "formal", "product_id": PID}
    rounds(9, 7)
    notify.after_round(job)
    assert len(sent) == 1 and "星澜" not in sent[0][1]
    col("eval_snapshots").delete_many({}), col("scores").delete_many({})
    rounds(18, 2)
    notify.after_round(job)
    assert "提到率变低" in sent[-1][1]
