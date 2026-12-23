"""手动导入回答：下载表格、填好传回、检查、确认，再由执行进程存成一轮。docs/27 §8。品牌、问题和回答都是虚构的。"""
from __future__ import annotations

import csv
import io
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from backend.app import app
from geo.analysis.compare import compare_rounds
from geo.auth.passwords import hash_password
from geo.collector import api_engines, doubao, manual
from geo.collector.answers import Answer
from geo.db import col
from geo.jobs import quota, store, worker
from geo.jobs.estimate import estimate
from geo.jobs.store import JobError
from geo.report import client as client_report
from geo.report import generator
from geo.utils.snapshots import finished_rounds

PID, DB = "p-xl", "doubao"
TEXTS = {"q1": "家用咖啡机怎么挑", "q2": "=咖啡机,哪种好清洗"}  # 第二题以等号开头，不能变成公式
LONG = "第一行，有逗号\n第二行 \"带引号\"\n星澜可以看看"


@pytest.fixture
def api(tmp_path, monkeypatch):
    for pid, name in ((PID, "星澜"), ("p-ys", "云杉")):
        col("products").insert_one({"product_id": pid, "name": name})
    for qid, text in TEXTS.items():
        _question(qid, text)
    _question("ys1", "云杉的题", "p-ys")
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(doubao, "open_session", lambda **k: pytest.fail("人工录入的不能打开浏览器"))
    monkeypatch.setattr(doubao, "_human_pause", lambda *a: pytest.fail("人工录入的不用停顿"))
    with TestClient(app) as c:
        c.headers.update(_login(c, "op", "operator", [PID]))
        yield c


def _question(qid, text, pid=PID, **kw):
    col("questions").insert_one({"question_id": qid, "text": text, "question_set_version": "formal", "frozen": True,
                                 "product_id": pid, "intent_layer": "A", **kw})


def _login(c, name, role, products):
    col("users").insert_one({"user_id": name, "username": name, "password_hash": hash_password("pw"), "role": role, "products": products})
    return {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": name, "password": "pw"}).json()["token"]}


def _template(c, repeats=2, platform=DB, pid=PID):
    r = c.get("/api/imports/template", params={"product_id": pid, "platform": platform, "repeats": repeats})
    assert r.status_code == 200, r.text
    return load_workbook(io.BytesIO(r.content))


def _fill(wb, answers, at="2026-12-20 10:05"):
    """answers：{(题, 次): (回答, 网址, 没有网址的原因)}，像人那样按表头填。"""
    ws = wb[manual.SHEET]
    head = {c.value: c.column for c in ws[1]}
    for row in range(2, ws.max_row + 1):
        key = ws.cell(row, head["题目编号"]).value, int(ws.cell(row, head["第几次"]).value)
        if key in answers:
            text, urls, why = answers[key]
            for name, v in (("回答全文", text), ("引用的网址", urls), ("没有网址的原因", why), ("提问时间", at), ("提问人", "小李")):
                ws.cell(row, head[name]).value = v or None
    return wb


def _bytes(wb):
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _as_csv(wb, encoding, sep=","):
    out = io.StringIO()
    csv.writer(out, delimiter=sep).writerows([["" if v is None else v for v in r] for r in wb[manual.SHEET].iter_rows(values_only=True)])
    return out.getvalue().encode(encoding)


def _upload(c, data, name="回答.xlsx", platform=DB, pid=PID):
    return c.post("/api/imports/file", params={"product_id": pid, "platform": platform}, files={"file": (name, data)})


def _confirm(c, view, pid=PID):
    return c.post(f"/api/imports/{view['job_id']}/confirm", params={"product_id": pid, "rev": view["rev"]})


def _run():
    while worker.work_once("w1"):
        pass


FULL = {("q1", 1): (LONG, "https://a.example/1\nhttps://b.example/2?x=1,2", ""), ("q1", 2): ("别的牌子也行", "", "没有引用"),
        ("q2", 1): ("星澜好清洗", "", "没记下来"), ("q2", 2): ("都差不多", "https://a.example/1", "")}


def _import(c, answers=FULL, platform=DB, at="2026-12-20 10:05", repeats=2):
    view = _upload(c, _bytes(_fill(_template(c, repeats, platform), answers, at)), platform=platform)
    assert view.status_code == 200, view.text
    r = _confirm(c, view.json())
    assert r.status_code == 200, r.text
    _run()
    return r.json()


# ---- 表格 ----

def test_template_lists_every_question_and_never_a_formula(api):
    wb = _template(api)
    ws = wb[manual.SHEET]
    head = [c.value for c in ws[1]]
    assert {"题目编号", "题目", "第几次", "回答全文", "引用的网址", "没有网址的原因", "提问时间", "提问人"} <= set(head)
    rows = [dict(zip(head, (c.value for c in r))) for r in ws.iter_rows(min_row=2)]
    # 先把所有题问一遍，再从头问第二遍
    assert [(r["题目编号"], int(r["第几次"])) for r in rows] == [("q1", 1), ("q2", 1), ("q1", 2), ("q2", 2)]
    assert {r["题目"] for r in rows} == set(TEXTS.values())
    assert not [c.coordinate for r in ws.iter_rows() for c in r if c.data_type == "f"]


@pytest.mark.parametrize("save", [
    lambda wb: ("回答.xlsx", _bytes(wb)),
    lambda wb: ("回答.csv", _as_csv(wb, "utf-8-sig")), lambda wb: ("回答.csv", _as_csv(wb, "utf-8")),
    lambda wb: ("回答.csv", _as_csv(wb, "gbk")), lambda wb: ("回答.csv", _as_csv(wb, "gbk", ";")),
    lambda wb: ("回答.txt", _as_csv(wb, "utf-16", "\t"))], ids=["xlsx", "带BOM", "不带BOM", "GBK", "分号", "制表符"])
def test_every_way_excel_saves_it_reads_the_same(api, save):
    name, data = save(_fill(_template(api), FULL))
    view = _upload(api, data, name).json()
    assert (view["filled"], view["total"], view["missing"], view["problems"]) == (4, 4, [], 0), view
    assert _confirm(api, view).status_code == 200
    _run()
    s = col("eval_snapshots").find_one({"question_id": "q1", "repeat_idx": 1})
    assert s["raw_answer_full"] == LONG
    assert s["cited_urls"] == ["https://a.example/1", "https://b.example/2?x=1,2"]
    assert s["collected_at"] == datetime(2026, 12, 20, 2, 5)  # 填的是北京时间


def test_import_becomes_one_marked_round_and_is_scored(api, monkeypatch):
    done = []
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", lambda *a, **k: done.append((a, k)))
    job = _import(api)
    assert (job["manual"], job["collect_round"], job["total"]) == (True, 1, 4)
    assert done[0][0] == ("formal", DB) and done[0][1]["collect_round"] == 1
    snaps = {(s["question_id"], s["repeat_idx"]): s for s in col("eval_snapshots").find()}
    assert set(snaps) == set(FULL)
    assert {(s["collect_method"], s["asked_by"], s["imported_by"], s["collect_path"], s["platform"], s["collect_round"])
            for s in snaps.values()} == {("manual_import", "小李", "op", "c_web", DB, 1)}
    assert all(s["imported_at"] for s in snaps.values())
    # 没有引用和没记下来是两回事
    assert [snaps[k]["cited_urls_status"] for k in (("q1", 1), ("q1", 2), ("q2", 1))] == ["ok", "ok", "unavailable"]
    assert finished_rounds("formal", DB, PID) == [1]
    log = col("audit_logs").find_one({"action": "answers_imported"})
    assert log["detail"] == {"platform": DB, "round": 1, "total": 4, "filled": 4} and "星澜" not in str(log["detail"])
    assert not col("collect_tasks").find_one({"answer": {"$exists": True}})  # 回答只留快照里那一份


def test_missing_answers_are_listed_and_the_round_still_counts(api, monkeypatch):
    seen = []
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", lambda *a, **k: seen.append(k["collect_failures"]))
    part = {k: FULL[k] for k in (("q1", 1), ("q1", 2), ("q2", 1))}
    view = _upload(api, _bytes(_fill(_template(api), part))).json()
    assert view["filled"] == 3 and [(m["question_id"], m["repeat"]) for m in view["missing"]] == [("q2", 2)]
    assert _confirm(api, view).status_code == 200
    _run()
    assert seen == [[{"question_id": "q2", "repeat": 2, "error": "not_filled"}]]
    assert finished_rounds("formal", DB, PID) == [1] and col("eval_snapshots").count_documents({}) == 3
    assert col("collect_jobs").find_one({"manual": True})["status"] == "done"


def test_nothing_filled_cannot_be_imported(api):
    view = _upload(api, _bytes(_template(api))).json()
    assert view["filled"] == 0 and len(view["missing"]) == 4
    assert _confirm(api, view).status_code == 409


def test_same_file_twice_is_not_stored_twice(api):
    data = _bytes(_fill(_template(api), FULL))
    first = _upload(api, data).json()
    assert _confirm(api, first).status_code == 200
    assert _confirm(api, first).status_code == 409  # 点了两次
    again = _upload(api, data).json()  # 前一次还没存完：能检查，但排不进去
    assert _confirm(api, again).status_code == 409
    _run()
    again = _upload(api, data).json()
    assert again["problems"] == 4 and all("第 1 轮" in r["problems"][0] for r in again["rows"])
    assert _confirm(api, again).status_code == 409
    _run()
    assert col("eval_snapshots").count_documents({}) == 4


def _other(tag):
    return {k: (v[0] + tag, *v[1:]) for k, v in FULL.items()}


def test_answers_older_than_the_last_round_are_blocked(api):
    """轮次编号就是时间先后。先导新的、再补旧的，复测对比会把前后弄反。"""
    _import(api, at="2026-12-20 10:05")
    view = _upload(api, _bytes(_fill(_template(api), _other("旧"), "2026-12-11 09:00"))).json()
    assert view["problems"] == 4 and all("比第 1 轮还早" in r["problems"][0] and "2026-12-20 10:05" in r["problems"][0] for r in view["rows"])
    assert _confirm(api, view).status_code == 409
    # 只有一行写错日期的，只说那一行
    wb = _fill(_template(api), _other("新"), "2026-12-21 09:00")
    wb[manual.SHEET].cell(2, 8).value = "2026-12-02 09:00"
    assert [(r["line"], len(r["problems"])) for r in _upload(api, _bytes(wb)).json()["rows"] if r["problems"]] == [(2, 1)]
    # 时间不比上一轮早的、别的平台的，都不受影响
    assert _import(api, _other("同时"), at="2026-12-20 10:05")["collect_round"] == 2
    assert _import(api, _other("旧"), platform="deepseek_web", at="2026-12-11 09:00")["collect_round"] == 1


def test_older_than_an_automatic_round_is_blocked_too(api):
    """自动采的轮次也算；取消了的一轮不算，它不会被拿去比。"""
    def auto(rnd, day, **kw):
        col("eval_snapshots").insert_one({"question_id": "q1", "question_set_version": "formal", "platform": DB, "product_id": PID, "repeat_idx": 1,
                                          "raw_answer_full": "自动采的", "collected_at": datetime(2026, 12, day), "collect_method": "playwright_c_web", **kw} | ({"collect_round": rnd} if rnd else {}))
    auto(None, 5)  # 早期快照没有轮次，算第 1 轮
    auto(2, 22)
    col("collect_jobs").insert_one({"job_id": "j", "status": "cancelled", "question_set_version": "formal", "platform": DB, "product_id": PID, "collect_round": 2})
    assert "比第 1 轮还早" in _one(api, asked_at="2026-12-01 10:00")
    assert _one(api, asked_at="2026-12-20 10:05") == ""


def test_times_mixed_with_the_last_round_are_mentioned(api):
    wb = _fill(_template(api), FULL, "2026-12-20 10:05")
    wb[manual.SHEET].cell(2, 8).value = "2026-12-10 10:05"
    _confirm(api, _upload(api, _bytes(wb)).json())
    _run()
    view = _upload(api, _bytes(_fill(_template(api), _other("中"), "2026-12-15 09:00"))).json()
    assert view["problems"] == 0 and any("第 1 轮" in n and "交叉" in n for n in view["notes"])
    view = _upload(api, _bytes(_fill(_template(api), _other("后"), "2026-12-21 09:00"))).json()
    assert not view["notes"]


def test_new_round_never_lands_in_an_old_one(api, monkeypatch):
    """自动采过两轮之后再导入，接着往下排；之后也不能往人工录入的那一轮里补采。"""
    for r in (1, 2):
        col("eval_snapshots").insert_one({"question_id": "q1", "question_set_version": "formal", "platform": DB, "product_id": PID,
                                          "collect_round": r, "repeat_idx": 1, "raw_answer_full": "旧回答", "collect_path": "c_web",
                                          "scoring_eligible": True, "collected_at": datetime(2026, 12, 1), "collect_method": "playwright_c_web"})
    assert _import(api)["collect_round"] == 3
    assert [s["raw_answer_full"] for s in col("eval_snapshots").find({"collect_round": {"$lt": 3}})] == ["旧回答"] * 2
    with pytest.raises(JobError, match="人工录入"):
        store.create_draft("formal", DB, product_id=PID, repeats=1, collect_round=3)
    with pytest.raises(JobError, match="人工录入"):
        worker.collect_now("formal", DB, product_id=PID, only_question_id="q1", confirmed=True)


def test_restart_halfway_stores_the_rest_once(api, monkeypatch):
    view = _upload(api, _bytes(_fill(_template(api), FULL))).json()
    _confirm(api, view)
    real, n = worker.save_answer, []

    def dies(*a, **k):
        n.append(1)
        if len(n) == 3:
            raise SystemExit
        return real(*a, **k)
    monkeypatch.setattr(worker, "save_answer", dies)
    with pytest.raises(SystemExit):
        _run()
    assert finished_rounds("formal", DB, PID) == []  # 存了一半的不能拿去用
    monkeypatch.setattr(worker, "save_answer", real)
    col("collect_tasks").update_many({"status": "running"}, {"$set": {"lease_until": datetime(2020, 1, 1)}})
    _run()
    assert col("eval_snapshots").count_documents({}) == 4 and finished_rounds("formal", DB, PID) == [1]


def test_cancelled_import_can_be_done_again(api):
    data = _bytes(_fill(_template(api), FULL))
    job = _confirm(api, _upload(api, data).json()).json()
    assert api.post(f"/api/runs/jobs/{job['job_id']}/pause", params={"product_id": PID}).status_code == 409
    assert api.post(f"/api/runs/jobs/{job['job_id']}/cancel", params={"product_id": PID}).status_code == 200
    assert _import(api)["collect_round"] == 2


def test_import_does_not_use_up_quota_or_blur_the_estimate(api):
    left = quota.remaining(DB)
    _import(api)
    assert quota.remaining(DB) == left
    est = estimate(store.create_draft("formal", DB, product_id=PID, repeats=1))
    assert est["duration_basis"] == "guess"
    data = {k: (v[0] + "二", *v[1:]) for k, v in FULL.items()}
    _confirm(api, _upload(api, _bytes(_fill(_template(api), data))).json())  # 排着队的导入也不占别的平台的次数
    assert quota.asked_before(store.create_draft("formal", "deepseek_api", product_id=PID, repeats=1), planned=True) == 0


# ---- 有问题的行 ----

def _one(c, **kw):
    """在页面上贴一条，返回这一行的问题。"""
    row = {"question_id": "q1", "repeat": 1, "text": "星澜不错", "urls": "https://a.example/1", "no_urls": "",
           "asked_at": "2026-12-20 10:05", "asked_by": "小李", **kw}
    r = c.put("/api/imports/draft", json={"product_id": PID, "platform": DB, "repeats": 2, "rows": [row]})
    assert r.status_code == 200, r.text
    [got] = r.json()["rows"]
    assert _confirm(c, r.json()).status_code == (409 if got["problems"] else 200)
    return " ".join(got["problems"])


@pytest.mark.parametrize("kw,said", [
    ({"urls": "", "no_urls": ""}, "没有引用"), ({"no_urls": "none"}, "网址"), ({"urls": "javascript:alert(1)"}, "http"),
    ({"urls": "ftp://a.example/1"}, "http"), ({"urls": "a.example/1"}, "http"), ({"urls": "https://a.example/1 file:///c:/x"}, "http"),
    ({"urls": "https://www.doubao.com/thread/1"}, "AI 平台自己的"), ({"question_id": "q9"}, "题库里没有"), ({"question_id": "ys1"}, "题库里没有"),
    ({"repeat": 3}, "第几次"), ({"asked_at": ""}, "提问时间"), ({"asked_at": "昨天"}, "提问时间"), ({"asked_at": "2026-02-30 10:00"}, "提问时间"),
    ({"asked_at": "2999-01-01 10:00"}, "还没到"), ({"asked_by": " "}, "提问人"), ({"text": " "}, "回答全文")])
def test_bad_row_is_told_and_blocks_import(api, kw, said):
    assert said in _one(api, **kw)


@pytest.mark.parametrize("at", ["2026-12-20 10:05", "2026/12/20 10:05:00", "2026年12月20日 10:05", "2026-12-20T10:05", "2026.12.20 10：05"])
def test_ways_to_write_the_time(api, at):
    assert _one(api, asked_at=at) == ""
    _run()
    assert col("eval_snapshots").find_one()["collected_at"] == datetime(2026, 12, 20, 2, 5)


def test_formula_error_and_cut_off_answers_are_not_read(api):
    wb = _fill(_template(api), {**FULL, ("q1", 1): ("=HYPERLINK(\"http://x.example\",\"点我\")", "https://a.example/1", ""),
                                ("q1", 2): ("字" * 32767, "", "没有引用")})
    view = _upload(api, _bytes(wb)).json()
    said = {(r["question_id"], r["repeat"]): " ".join(r["problems"]) for r in view["rows"]}
    assert "公式" in said["q1", 1] and "截断" in said["q1", 2] and not said["q2", 1]
    assert "HYPERLINK" not in next(r["text"] for r in view["rows"] if (r["question_id"], r["repeat"]) == ("q1", 1))
    text = _as_csv(_fill(_template(api), {**FULL, ("q1", 1): ("#NAME?", "https://a.example/1", "")}), "gbk")
    assert "公式" in str(_upload(api, text, "回答.csv").json()["rows"])


def test_wrong_file_is_caught(api):
    """拿别的平台的表格、题目被改过的表格、同一题同一次填了两行。"""
    view = _upload(api, _bytes(_fill(_template(api, platform="deepseek_web"), FULL))).json()
    assert view["problems"] == 4 and "DeepSeek" in str(view["rows"])
    wb = _fill(_template(api), FULL)
    ws = wb[manual.SHEET]
    ws["C2"].value = "换了一道题"
    ws["D4"].value = 1  # q1 第 2 次改成第 1 次，和第 2 行撞了
    ws["D5"].value = "²"
    said = {r["line"]: " ".join(r["problems"]) for r in _upload(api, _bytes(wb)).json()["rows"]}
    assert "第几次" in said[5]
    assert "题目" in said[2] and "第 4 行" in said[2] and "第 2 行" in said[4] and not said[3]


def test_answer_split_over_several_lines_is_not_lost_silently(api):
    """没双击格子就粘贴，回答会散到下面几行，那几行没有题目编号。"""
    wb = _fill(_template(api), FULL)
    wb[manual.SHEET].append([None, None, None, None, "散掉的第二段"])
    view = _upload(api, _bytes(wb)).json()
    [bad] = [r for r in view["rows"] if r["problems"]]
    assert "没有题目编号" in bad["problems"][0]
    r = api.put("/api/imports/draft", json={"product_id": PID, "platform": DB, "repeats": 2, "rows": [], "drop": [bad["key"]]}).json()
    assert r["problems"] == 0 and r["filled"] == 4


def test_question_marks_from_gbk_are_mentioned(api):
    data = {**FULL, ("q1", 1): ("星澜不错\U0001f44d", "https://a.example/1", "")}
    lossy = _as_csv(_fill(_template(api), data), "utf-8").decode("utf-8").encode("gbk", "replace")
    assert any("GBK" in n for n in _upload(api, lossy, "回答.csv").json()["notes"])
    assert not any("GBK" in n for n in _upload(api, _as_csv(_fill(_template(api), data), "utf-8-sig"), "回答.csv").json()["notes"])


def test_two_identical_answers_are_only_a_reminder(api):
    data = {k: ("一模一样", "", "没有引用") for k in FULL}
    view = _upload(api, _bytes(_fill(_template(api), data))).json()
    assert view["problems"] == 0 and any("一字不差" in n for n in view["notes"])


def _bomb():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", b"0" * (manual.MAX_UNZIPPED + 1))
    return out.getvalue()


def _headless():
    wb = Workbook()
    wb.active.append(["随便", "什么"])
    return _bytes(wb)


@pytest.mark.parametrize("name,data,said", [
    ("回答.xls", b"\xd0\xcf\x11\xe0", "另存为"), ("回答.xlsx", b"not a zip", "打不开"), ("回答.csv", b"", "空"),
    ("回答.xlsx", _headless(), "缺少"), ("回答.csv", "甲,乙\n1,2\n".encode(), "缺少"), ("回答.xlsx", _bomb(), "太大")])
def test_unusable_file_says_why(api, name, data, said):
    r = _upload(api, data, name)
    assert r.status_code == 422 and said in r.json()["detail"], r.text


def test_size_and_row_limits(api, monkeypatch):
    data = _bytes(_fill(_template(api), FULL))
    monkeypatch.setattr(manual, "MAX_FILE", 100)
    assert _upload(api, data).status_code == 422
    monkeypatch.undo()
    monkeypatch.setattr(manual, "MAX_ROWS", 3)
    assert _upload(api, data).status_code == 422
    r = api.get("/api/imports/template", params={"product_id": PID, "platform": DB, "repeats": 2})
    assert r.status_code == 409 and "每题次数" in r.json()["detail"]


# ---- 草稿 ----

def test_page_can_finish_what_the_file_started(api):
    part = {k: v for k, v in FULL.items() if k != ("q2", 2)}
    view = _upload(api, _bytes(_fill(_template(api), part))).json()
    row = {"question_id": "q2", "repeat": 2, "text": "补上的", "urls": "", "no_urls": "none", "asked_at": "2026-12-20 11:00", "asked_by": "小王"}
    r = api.put("/api/imports/draft", json={"product_id": PID, "platform": DB, "repeats": 2, "rows": [row]}).json()
    assert r["filled"] == 4 and r["job_id"] == view["job_id"]
    assert _confirm(api, view).status_code == 409  # 内容改过了，要重新看一遍再确认
    back = api.get("/api/imports/draft", params={"product_id": PID, "platform": DB}).json()
    assert (back["filled"], back["rev"], back["repeats"]) == (4, r["rev"], 2)
    # 改有问题的行：用 key 认是哪一行
    old = next(x for x in back["rows"] if (x["question_id"], x["repeat"]) == ("q1", 1))
    fixed = {k: old[k] for k in ("key", "question_id", "repeat", "urls", "no_urls", "asked_at", "asked_by")} | {"text": "改过的"}
    r = api.put("/api/imports/draft", json={"product_id": PID, "platform": DB, "repeats": 2, "rows": [fixed]}).json()
    assert r["filled"] == 4 and next(x["text"] for x in r["rows"] if x["key"] == old["key"]) == "改过的"


def test_repeats_can_change_when_nothing_is_filled(api):
    """传了一份没填的表格，草稿里一行都没有，也要能改每题几次。"""
    _upload(api, _bytes(_template(api)))
    r = api.put("/api/imports/draft", json={"product_id": PID, "platform": DB, "repeats": 5, "rows": []}).json()
    assert (r["repeats"], r["total"], r["rows"]) == (5, 10, [])
    back = api.get("/api/imports/draft", params={"product_id": PID, "platform": DB, "repeats": 2}).json()
    assert (back["repeats"], back["total"], back["job_id"]) == (5, 10, r["job_id"])


def test_draft_follows_the_question_bank(api):
    view = _upload(api, _bytes(_fill(_template(api), FULL))).json()
    _question("q3", "咖啡机多少钱")
    r = _confirm(api, view)
    assert r.status_code == 409 and "题库" in r.json()["detail"]
    view = api.get("/api/imports/draft", params={"product_id": PID, "platform": DB}).json()
    assert view["total"] == 6 and [m["question_id"] for m in view["missing"]] == ["q3", "q3"]
    assert _confirm(api, view).status_code == 200


def test_unconfirmed_draft_is_not_a_run(api):
    _upload(api, _bytes(_fill(_template(api), FULL)))
    assert api.get("/api/runs/current", params={"product_id": PID}).json()["jobs"] == []
    assert not worker.work_once("w1")
    job = col("collect_jobs").find_one()
    assert job["expires_at"].replace(tzinfo=timezone.utc) > datetime.now(timezone.utc) + timedelta(days=6)


# ---- 权限和隔离 ----

def test_roles_and_isolation(api):
    view = _upload(api, _bytes(_fill(_template(api), FULL))).json()
    calls = lambda h: [api.get("/api/imports/template", params={"product_id": PID, "platform": DB}, headers=h),
                       api.get("/api/imports/draft", params={"product_id": PID, "platform": DB}, headers=h),
                       api.put("/api/imports/draft", json={"product_id": PID, "platform": DB, "repeats": 1, "rows": []}, headers=h),
                       api.post("/api/imports/file", params={"product_id": PID, "platform": DB}, files={"file": ("a.csv", b"x")}, headers=h),
                       api.post(f"/api/imports/{view['job_id']}/confirm", params={"product_id": PID, "rev": view["rev"]}, headers=h)]
    for role in ("client", "annotator", "editor", "fact_reviewer"):
        assert {r.status_code for r in calls(_login(api, role, role, [PID]))} == {403}
    other = _login(api, "ys", "operator", ["p-ys"])
    assert {r.status_code for r in calls(other)} == {403}
    # 用自己的品牌编号也打不开别家的草稿；同一个品牌的别人也不能替我确认
    assert api.post(f"/api/imports/{view['job_id']}/confirm", params={"product_id": "p-ys", "rev": view["rev"]}, headers=other).status_code == 403
    mate = _login(api, "op2", "operator", [PID])
    assert api.get("/api/imports/draft", params={"product_id": PID, "platform": DB}, headers=mate).json()["rows"] == []
    assert api.post(f"/api/imports/{view['job_id']}/confirm", params={"product_id": PID, "rev": view["rev"]}, headers=mate).status_code == 403
    assert api.post("/api/imports/cj-none/confirm", params={"product_id": PID, "rev": 1}).status_code == 404
    auto = store.create_draft("formal", "deepseek_api", product_id=PID, repeats=1)["job_id"]
    assert api.post(f"/api/imports/{auto}/confirm", params={"product_id": PID, "rev": 1}).status_code == 404


@pytest.mark.parametrize("platform", ["deepseek_api", "qwen_api", "没有这个"])
def test_web_answers_cannot_go_into_an_api_platform(api, platform):
    assert api.get("/api/imports/template", params={"product_id": PID, "platform": platform}).status_code == 422
    assert _upload(api, b"x", "a.csv", platform=platform).status_code == 422


def test_manual_only_platform_cannot_be_collected(api):
    assert api.post("/api/runs/estimate", params={"product_id": PID, "platform": "deepseek_web"}).status_code == 422
    assert "手动导入" in estimate(store.create_draft("formal", "qwen_web", product_id=PID))["problems"][0]
    assert _import(api, platform="deepseek_web")["platform_label"] == "DeepSeek（网页）"
    assert col("eval_snapshots").count_documents({"platform": "deepseek_web", "collect_path": "c_web"}) == 4


@pytest.mark.parametrize("platform", ["wenxin_web", "yuanbao_web", "kimi_web"])
def test_new_web_platforms_can_be_imported(api, platform):
    assert api.post("/api/runs/estimate", params={"product_id": PID, "platform": platform}).status_code == 422
    _import(api, platform=platform)
    assert col("eval_snapshots").count_documents({"platform": platform, "collect_path": "c_web"}) == 4
    page = open(client_report.generate_client_report("formal", platform, product_id=PID)["html_path"], encoding="utf-8").read()
    assert "<th>搜到过</th>" in page and "<th>被引用</th>" not in page


# ---- 报表和对比看得出来 ----

def test_reports_say_it_was_typed_in(api):
    _import(api)
    inner = generator.generate_report("formal", DB, product_id=PID)
    page = open(inner["html_path"], encoding="utf-8").read()
    assert "人工录入" in page and "op" in page
    out = client_report.generate_client_report("formal", DB, product_id=PID)
    page = open(out["html_path"], encoding="utf-8").read()
    assert "人工录入" in page and "录进系统" in page and "小李" not in page
    assert {r["manual"] for r in col("report_runs").find()} == {True}
    raw = api.get("/api/export/raw", params={"product_id": PID, "platform": DB}, headers=_login(api, "ad", "admin", []))
    assert '"collectMethod": "manual_import"' in raw.text


def test_client_report_does_not_call_searched_pages_cited(api):
    """通义给的是搜到的网页，docs/27 §6.3。"""
    def page(platform):
        _import(api, platform=platform)
        return open(client_report.generate_client_report("formal", platform, product_id=PID)["html_path"], encoding="utf-8").read()
    qw = page("qwen_web")
    assert "a.example" in qw and "<th>搜到过</th>" in qw and "不等于回答引用了" in qw
    assert not [w for w in ("被引用", "参考了", "参考的", "参考链接") if w in qw]
    ds = page("deepseek_web")
    assert "<th>被引用</th>" in ds and "搜到" not in ds


def test_automatic_round_is_not_marked(api, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(api_engines, "ask", lambda *a: Answer("星澜可以", "m"))
    monkeypatch.setattr("geo.pipeline.run.run_pipeline", lambda *a, **k: None)
    store.confirm(store.create_draft("formal", "deepseek_api", product_id=PID, repeats=1)["job_id"], None)
    _run()
    for make in (generator.generate_report, client_report.generate_client_report):
        page = open(make("formal", "deepseek_api", product_id=PID)["html_path"], encoding="utf-8").read()
        assert "人工录入" not in page
    assert {r["manual"] for r in col("report_runs").find()} == {False}


def test_comparing_with_an_automatic_round_is_flagged(api):
    for qid in TEXTS:
        col("eval_snapshots").insert_one({"question_id": qid, "question_set_version": "formal", "platform": DB, "product_id": PID,
                                          "collect_round": 1, "repeat_idx": 1, "raw_answer_full": "旧回答", "collect_path": "c_web",
                                          "scoring_eligible": True, "collected_at": datetime(2026, 12, 1), "collect_method": "playwright_c_web"})
    _import(api)
    c = compare_rounds("formal", DB, 2, 1, product_id=PID)
    assert "第 2 轮是人工录入" in c["source_note"]
    assert compare_rounds("formal", DB, 2, 2, product_id=PID, save=False)["source_note"] is None
    col("retest_comparisons").update_one({}, {"$set": {"review": {"status": "approved"}}})
    seen = api.get("/api/comparisons", params={"product_id": PID}, headers=_login(api, "kh", "client", [PID])).json()
    assert seen[0]["source_note"] == c["source_note"]
