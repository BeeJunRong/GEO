"""客户版报表：只放客户能核对的数字；管理员审核通过后客户才看得到。"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.report import generator
from geo.report.client import generate_client_report

PID, BRAND = "p-star", "星澜"
AT = datetime(2026, 12, 20, 17, tzinfo=timezone.utc)  # 北京时间 12 月 21 日
INTERNAL_WORDS = ("综合分", "GEO", "位次", "推荐", "准确率", "诊断", "MR", "PR", "RS", "ACC",
                  "snapshot", "快照", "formal", "r4.", "模型辅助")


@pytest.fixture(autouse=True)
def product(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    col("products").insert_one({"product_id": PID, "name": BRAND,
                                "match": {"names": [BRAND], "aliases": ["XINGLAN"], "exclude": ["星澜湾"]}})


def ask(qid, answers, brand=False, platform="doubao", rnd=1, pid=PID, sites=(), status=None):
    """问一个问题若干次；answers 是每次的回答，sites 是每次回答引用的网站。"""
    if not col("questions").find_one({"question_id": qid}):
        col("questions").insert_one({
            "question_id": qid, "text": f"咖啡机怎么挑{qid}", "question_set_version": "formal", "frozen": True,
            "contains_brand_word": brand, "product_id": pid})
    for i, a in enumerate(answers, 1):
        col("eval_snapshots").insert_one({
            "question_id": qid, "question_set_version": "formal", "platform": platform, "collect_round": rnd,
            "collect_path": "c_web" if platform == "doubao" else "official_api", "scoring_eligible": True,
            "is_sample": False, "product_id": pid, "raw_answer_full": a, "repeat_idx": i, "collected_at": AT,
            "cited_urls": [f"https://www.{h}/x" for h in sites],
            **({"cited_urls_status": status} if status else {})})


def page(platform="doubao", **kw):
    r = generate_client_report("formal", platform, product_id=PID, **kw)
    return open(r["html_path"], encoding="utf-8").read()


def text(html):
    body = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


YES, NO = f"可以看看{BRAND}。", "可以看看别的牌子。"


# ---- 内容 ----
def test_only_client_numbers_are_shown():
    for i in range(5):
        ask(f"q{i}", [YES, YES, NO, NO, NO], sites=("a.example",))
    ask("b1", [YES] * 5, brand=True)
    t = text(page())
    assert "40%" in t and "25 个回答" in t and "10 个提到" in t
    assert "100 次里大约 23 到 59 次" in t      # 按回答数
    assert "5 个问题里有 5 个" in t             # 有提及的问题
    assert "a.example" in t and "2026年12月21日" in t and "豆包" in t and "网页" in t
    assert "不构成效果承诺" in t
    for w in INTERNAL_WORDS:
        assert w not in t, w


def test_mention_uses_brand_config():
    """别名算提到，剔除词不算；和打分口径一致，但不依赖有没有打过分。"""
    ask("q1", ["XINGLAN 不错", "去星澜湾逛逛", "星澜湾有卖星澜的", NO])
    t = text(page())
    assert "4 个回答" in t and "2 个提到" in t
    assert "只出现在「星澜湾」里的不算" in t      # 客户点开原文核对时，要能对上


def test_no_excluded_words_no_note():
    col("products").update_one({}, {"$set": {"match.exclude": []}})
    ask("q1", [YES])
    assert "里的不算" not in text(page())


def test_questions_not_asked_are_not_called_failed():
    """快速模式只问一部分题，题库后来也会加题：不能说成「问了没拿到」。"""
    ask("q1", [YES] * 5)
    assert "题库里有 1 个不带品牌名的问题，这一轮 1 个拿到了回答。 " in text(page())
    ask("q2", [])
    t = text(page())
    assert "题库里有 2 个不带品牌名的问题，这一轮 1 个拿到了回答。其余的没有问，或没拿到回答" in t


def test_never_mentioned():
    for i in range(20):
        ask(f"q{i}", [NO] * 5)
    t = text(page())
    assert "都没有提到" in t and "100 次里大约 0 到 4 次" in t and "样本小" not in t


def test_always_mentioned():
    for i in range(20):
        ask(f"q{i}", [YES] * 5)
    t = text(page())
    assert "都提到了" in t and "100%" in t and "100 次里大约 96 到 100 次" in t


def test_no_answers_shows_no_data_not_zero():
    ask("q1", ["", "  "])
    t = text(page())
    assert "没有数据" in t and "没有来源数据" in t and "没有拿到回答" in t and "0%" not in t
    assert not re.search(r"大约 \d", t)


def test_small_sample_is_flagged():
    ask("q1", [YES, NO])
    assert "样本小" in text(page())


def test_single_repeat():
    for i in range(3):
        ask(f"q{i}", [YES], sites=("a.example",))
    t = text(page())
    assert "每个问题只问了 1 次" in t
    assert "不判断" in t          # 常驻来源
    assert "a.example" in t       # 来源网站照常列


def test_no_source_data():
    ask("q1", [YES] * 5, platform="qwen_api", status="unavailable")
    t = text(page("qwen_api"))
    assert "没有来源数据" in t and "没有反复出现的网站" not in t


def test_resident_sites_and_registered_content():
    ask("q1", [YES] * 5, sites=("a.example", "b.example"))
    ask("q2", [NO] * 5, sites=("a.example",))
    ask("q3", [NO] * 5)
    col("publish_records").insert_one({"record_id": "r1", "product_id": PID, "published_url": "https://a.example/p"})
    t = text(page())
    assert "a.example 10 次 2 个问题 登记过" in t
    assert "b.example 5 次 1 个问题 没有登记" in t
    assert "咖啡机怎么挑q1 a.example 5/5，登记过 b.example 5/5，没有登记" in t


def test_brand_questions_listed_separately():
    ask("q1", [NO] * 5)
    ask("b1", [YES] * 5, brand=True, sites=("b.example",))
    t = text(page())
    assert "都没有提到" in t                    # 主数字不受影响
    assert "问题里已经写了「星澜」" in t and "5 个回答里有 5 个提到" in t


def test_only_brand_questions_means_no_rate():
    ask("b1", [YES] * 5, brand=True)
    t = text(page())
    assert "没有数据" in t and "5 个回答里有 5 个提到" in t
    assert "没有可用的回答" not in t           # 有回答，只是都来自带品牌名的问题


def test_platforms_are_never_merged():
    ask("q1", [YES] * 5)
    ask("q1", [NO] * 5, platform="deepseek_api")
    web, api = text(page()), text(page("deepseek_api"))
    assert "都提到了" in web and "DeepSeek" not in web
    assert "都没有提到" in api and "豆包" not in api and "官方接口" in api
    assert "5 个回答" in web and "5 个回答" in api


def test_period_uses_beijing_dates():
    ask("q1", [YES] * 2)
    col("eval_snapshots").update_one({"repeat_idx": 2}, {"$set": {"collected_at": datetime(2026, 12, 22, 1)}})
    assert "2026年12月21日至22日" in text(page())
    col("eval_snapshots").update_one({"repeat_idx": 2}, {"$set": {"collected_at": datetime(2027, 1, 2, 1)}})
    assert "2026年12月21日至2027年1月2日" in text(page())


def test_only_one_round():
    ask("q1", [YES] * 5, rnd=1)
    ask("q1", [NO] * 5, rnd=2)
    assert "都没有提到" in text(page())
    assert "都提到了" in text(page(collect_round=1))


def test_sample_data_is_never_included():
    ask("q1", [YES] * 5)
    col("eval_snapshots").update_many({}, {"$set": {"is_sample": True}})
    assert "没有数据" in text(page())


def test_text_from_data_is_escaped():
    ask("q1", [YES] * 5, sites=("a.example",))
    col("questions").update_one({"question_id": "q1"}, {"$set": {"text": "<script>alert(1)</script>"}})
    col("products").update_one({}, {"$set": {"name": "<b>星</b>"}})
    html = page()
    assert "<script" not in html and "<b>星" not in html


# ---- 审核和可见范围 ----
@pytest.fixture()
def api():
    with TestClient(app) as c:
        def login(name, role, products=(PID,)):
            col("users").insert_one({"user_id": name, "username": name, "password_hash": hash_password("pw"),
                                     "role": role, "products": list(products)})
            token = c.post("/api/auth/login", json={"username": name, "password": "pw"}).json()["token"]
            return {"Authorization": f"Bearer {token}"}
        c.login = login
        yield c


def _make(api, admin):
    ask("q1", [YES] * 5)
    r = api.post(f"/api/reports/client?product_id={PID}&platform=doubao", headers=admin)
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def _list(api, who):
    r = api.get(f"/api/reports?product_id={PID}", headers=who)
    assert r.status_code == 200
    return r.json()


def _same_as_missing(api, who, run_id):
    for action in ("view", "download"):
        got = api.get(f"/api/reports/{run_id}/{action}", headers=who)
        missing = api.get(f"/api/reports/no-such/{action}", headers=who)
        assert (got.status_code, got.content) == (404, missing.content)


def test_client_sees_report_only_after_approval(api):
    admin, cli = api.login("adm", "admin"), api.login("cli", "client")
    rid = _make(api, admin)
    assert _list(api, cli) == []
    _same_as_missing(api, cli, rid)
    assert api.get(f"/api/reports/{rid}/view", headers=admin).status_code == 200  # 审核前要能先看

    assert api.post(f"/api/reports/{rid}/review", headers=admin,
                    json={"status": "approved", "note": "数字核对过"}).status_code == 200
    assert [r["run_id"] for r in _list(api, cli)] == [rid]
    assert BRAND in api.get(f"/api/reports/{rid}/view", headers=cli).text
    assert api.get(f"/api/reports/{rid}/download", headers=cli).status_code == 200

    assert api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "withdrawn"}).status_code == 200
    assert _list(api, cli) == []
    _same_as_missing(api, cli, rid)


def test_admin_can_always_find_what_client_sees(api):
    """内部版每次运行都会多一份。客户还能看到的旧报表，管理员必须在列表里找得到，才能撤回。"""
    admin, cli = api.login("adm", "admin"), api.login("cli", "client")
    rid = _make(api, admin)
    api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "approved"})
    col("report_runs").insert_many([{"run_id": f"in-{i}", "product_id": PID, "audience": "internal",
                                     "created_at": datetime(2027, 1, 1)} for i in range(60)])
    assert [r["run_id"] for r in _list(api, cli)] == [rid]
    assert rid in [r["run_id"] for r in _list(api, admin)]


def test_missing_report_is_explained_in_chinese(api):
    admin, cli = api.login("adm", "admin"), api.login("cli", "client")
    rid = _make(api, admin)
    for who in (admin, cli):
        assert api.get("/api/reports/no-such/view", headers=who).json()["detail"] == "没有这份报表"
    api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "approved"})
    (generator.REPORT_DIR / f"{rid}.html").unlink()
    assert "报表文件找不到了" in api.get(f"/api/reports/{rid}/view", headers=cli).json()["detail"]


def test_client_list_hides_internal_fields(api):
    admin, cli = api.login("adm", "admin"), api.login("cli", "client")
    rid = _make(api, admin)
    api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "approved", "note": "内部备注"})
    row = _list(api, cli)[0]
    assert set(row) == {"run_id", "platform", "platform_label", "collect_round", "created_at", "summary", "scope"}
    assert row["platform_label"] == "豆包（网页）" and row["summary"]["k"] == 5


def test_old_and_internal_reports_stay_internal(api):
    """旧报表没有 audience 字段，按内部版处理：客户看不到，管理员和运营照常能看。"""
    admin, op, cli = api.login("adm", "admin"), api.login("op", "operator"), api.login("cli", "client")
    path = generator.REPORT_DIR / "old.html"
    path.write_text("旧报表", encoding="utf-8")
    col("report_runs").insert_one({"run_id": "old", "product_id": PID, "html_path": str(path), "created_at": AT})
    ask("q1", [YES])
    inner = generator.generate_report("formal", "doubao", language="zh", product_id=PID)["run_id"]
    for rid in ("old", inner):
        _same_as_missing(api, cli, rid)
        for who in (admin, op):
            assert api.get(f"/api/reports/{rid}/view", headers=who).status_code == 200
            assert rid in [r["run_id"] for r in _list(api, who)]
        r = api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "approved"})
        assert r.status_code == 409
        _same_as_missing(api, cli, rid)
    assert _list(api, cli) == []


def test_internal_report_flagged_approved_is_still_hidden(api):
    """就算有人直接改库把内部版标成通过，也不能给客户看。"""
    cli = api.login("cli", "client")
    path = generator.REPORT_DIR / "x.html"
    path.write_text("内部", encoding="utf-8")
    col("report_runs").insert_one({"run_id": "x", "product_id": PID, "html_path": str(path), "created_at": AT,
                                   "audience": "internal", "review": {"status": "approved"}})
    assert _list(api, cli) == []
    _same_as_missing(api, cli, "x")


def test_client_cannot_reach_other_brand(api):
    admin = api.login("adm", "admin")
    other = api.login("cli2", "client", products=["p-other"])
    rid = _make(api, admin)
    api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "approved"})
    _same_as_missing(api, other, rid)
    assert api.get(f"/api/reports?product_id={PID}", headers=other).status_code == 403


def test_deleted_report_disappears(api):
    admin, cli = api.login("adm", "admin"), api.login("cli", "client")
    rid = _make(api, admin)
    api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "approved"})
    api.delete(f"/api/reports/{rid}", headers=admin)
    assert _list(api, cli) == []
    _same_as_missing(api, cli, rid)
    assert api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": "withdrawn"}).status_code == 404


def test_only_admin_reviews(api):
    admin, op, cli = api.login("adm", "admin"), api.login("op", "operator"), api.login("cli", "client")
    rid = _make(api, admin)
    for who in (op, cli):
        assert api.post(f"/api/reports/{rid}/review", headers=who, json={"status": "approved"}).status_code == 403
    assert api.post(f"/api/reports/client?product_id={PID}", headers=cli).status_code == 403
    assert api.post(f"/api/reports/client?product_id={PID}", headers=op).status_code == 200


def test_review_steps_and_audit(api):
    admin = api.login("adm", "admin")
    rid = _make(api, admin)

    def review(status):
        return api.post(f"/api/reports/{rid}/review", headers=admin, json={"status": status}).status_code
    assert review("withdrawn") == 409       # 还没通过，没有可撤回的
    assert review("draft") == 422
    assert review("approved") == 200 and review("approved") == 409
    assert review("withdrawn") == 200 and review("approved") == 200
    r = col("report_runs").find_one({"run_id": rid})["review"]
    assert (r["status"], r["by"]) == ("approved", "adm") and r["at"]
    assert col("audit_logs").count_documents({"action": "review_report", "target": rid}) == 3
    assert col("audit_logs").count_documents({"action": "create_client_report"}) == 1


def test_unknown_platform_is_rejected(api):
    admin = api.login("adm", "admin")
    assert api.post(f"/api/reports/client?product_id={PID}&platform=none", headers=admin).status_code == 422
