"""复测对比：区间不重叠、且对照题没有同方向的变化，才说有变化。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.analysis.compare import compare_rounds, conclude
from geo.auth.passwords import hash_password
from geo.db import col
from geo.jobs import worker
from geo.utils.stats import wilson

PID = "p-retest"
AT = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _g(k, n, rnd=1):
    return {"round": rnd, "k": k, "n": n, "ci": wilson(k, n)}


def _run(base, cur, control=None):
    ctl = control and {"base": _g(*control[0]), "cur": _g(*control[1], 2)}
    return conclude(_g(*base), _g(*cur, 2), ctl)


# ---- 结论规则 ----
def test_changed_when_control_stays():
    c = _run((20, 100), (60, 100), ((10, 50), (11, 50)))
    assert c["status"] == "changed" and c["text"].startswith("有变化")
    assert "20%" in c["text"] and "60%" in c["text"] and "上升" in c["text"]


def test_changed_down():
    c = _run((60, 100), (20, 100), ((10, 50), (10, 50)))
    assert c["status"] == "changed" and "下降" in c["text"]


def test_overlap_is_not_a_change():
    c = _run((20, 100), (28, 100), ((10, 50), (10, 50)))
    assert c["status"] == "unchanged" and c["text"].startswith("没有测出变化")


@pytest.mark.parametrize("control", [
    ((10, 50), (32, 50)),   # 对照题自己也明显变了
    ((3, 15), (8, 15)),     # 对照题少，区间必然重叠，但变化幅度和目标题差不多
])
def test_control_moving_the_same_way_blocks_the_claim(control):
    c = _run((20, 100), (60, 100), control)
    assert c["status"] == "unchanged" and "对照题" in c["text"]


def test_control_moving_the_other_way_does_not_block():
    assert _run((20, 100), (60, 100), ((40, 50), (10, 50)))["status"] == "changed"


def test_no_control_means_no_conclusion():
    for cur in ((60, 100), (22, 100)):
        c = _run((20, 100), cur)
        assert c["status"] == "no_control" and c["text"] == "缺少对照题，不能下结论"


def test_no_data_and_single_round():
    ctl = ((1, 5), (1, 5))
    assert _run((0, 0), (0, 0), ctl)["status"] == "no_data"
    assert conclude(_g(1, 5, 1), _g(1, 5, 1), None)["status"] == "no_base"


# ---- 从库里取数 ----
def _ask(qid, base, cur, brand=False, control=False):
    col("questions").insert_one({"question_id": qid, "text": f"问题{qid}", "question_set_version": "formal",
                                 "frozen": True, "contains_brand_word": brand, "product_id": PID,
                                 **({"is_control": True} if control else {})})
    for rnd, hits in ((1, base), (2, cur)):
        for i in range(5):
            col("eval_snapshots").insert_one({
                "question_id": qid, "question_set_version": "formal", "platform": "doubao", "collect_round": rnd,
                "collect_path": "c_web", "scoring_eligible": True, "is_sample": False, "product_id": PID,
                "repeat_idx": i + 1, "raw_answer_full": "星澜不错" if i < hits else "别的牌子",
                "mentions_brand": i < hits, "collected_at": AT, "cited_urls": [],
                "model_or_product_version": "合成", "collect_method": "synthetic"})


def _seed():
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    for i in range(6):
        _ask(f"q{i}", 0, 5)
    for i in range(3):
        _ask(f"c{i}", 1, 1, control=True)
    _ask("b1", 5, 5, brand=True)


def test_compare_keeps_control_questions_apart():
    _seed()
    c = compare_rounds("formal", "doubao", 2, 1, product_id=PID)
    assert (c["base"]["k"], c["base"]["n"], c["cur"]["k"], c["cur"]["n"]) == (0, 30, 30, 30)
    assert (c["control"]["base"]["k"], c["control"]["base"]["n"], c["control"]["questions"]) == (3, 15, 3)
    assert c["conclusion"]["status"] == "changed" and c["review"]["status"] == "draft"
    saved = col("retest_comparisons").find_one({"comparison_id": c["comparison_id"]})
    assert saved["control"]["question_ids"] == ["c0", "c1", "c2"]


def test_both_rounds_use_the_same_brand_words():
    """上一轮之后才加的别名：两轮都按现在的写法重新找，不能把改配置算成变化。"""
    _seed()
    col("products").update_one({"product_id": PID}, {"$set": {"match": {"aliases": ["XINGLAN"]}}})
    col("eval_snapshots").update_many({"collect_round": 1, "question_id": {"$regex": "^q"}},
                                      {"$set": {"raw_answer_full": "XINGLAN 不错", "mentions_brand": False}})
    c = compare_rounds("formal", "doubao", 2, 1, product_id=PID)
    assert c["base"]["k"] == c["cur"]["k"] == 30 and c["conclusion"]["status"] == "unchanged"


def test_brand_question_is_never_a_control():
    _seed()
    col("questions").update_many({}, {"$set": {"is_control": False}})
    col("questions").update_one({"question_id": "b1"}, {"$set": {"is_control": True}})
    c = compare_rounds("formal", "doubao", 2, 1, product_id=PID)
    assert c["control"] is None and c["conclusion"]["status"] == "no_control"


# ---- 接口 ----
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


def test_mark_control_questions(api):
    _seed()
    op, cli = api.login("op", "operator"), api.login("cli", "client")

    def put(ids, who=op, pid=PID):
        return api.put("/api/retest/controls", headers=who, json={"product_id": pid, "question_ids": ids}).status_code
    marked = lambda: sorted(q["question_id"] for q in col("questions").find({"is_control": True}))  # noqa: E731
    assert put(["q0", "c0"]) == 200 and marked() == ["c0", "q0"]  # 整份替换，没勾的取消
    assert put(["b1"]) == 422 and put(["不存在"]) == 422 and marked() == ["c0", "q0"]
    assert put(["q0"], who=cli) == 403 and put(["q0"], pid="p-other") == 403
    assert col("audit_logs").count_documents({"action": "set_control_questions"}) == 1


def test_client_sees_only_approved_comparisons(api):
    _seed()
    admin, op, cli = api.login("adm", "admin"), api.login("op", "operator"), api.login("cli", "client")
    r = api.post(f"/api/retest?product_id={PID}", headers=op)
    assert r.status_code == 200, r.text
    assert worker.work_once("w1")  # 网页只排队，由执行进程去做
    cid = col("retest_comparisons").find_one()["comparison_id"]
    col("retest_comparisons").insert_many([
        {"comparison_id": "old", "product_id": PID, "created_at": AT, "delta_total": 0.1},   # 旧数据没有审核字段
        {"comparison_id": "nobody", "created_at": AT, "review": {"status": "approved"}}])    # 没写品牌的

    def seen(who):
        return api.get(f"/api/comparisons?product_id={PID}", headers=who).json()

    def review(status, who=admin, target=cid):
        return api.post(f"/api/comparisons/{target}/review", headers=who, json={"status": status}).status_code
    assert seen(cli) == [] and {"old", cid} <= {c["comparison_id"] for c in seen(op)}
    assert review("approved", who=op) == 403 and review("approved", target="none") == 404
    assert review("approved", target="old") == 409
    assert review("approved") == 200
    row = seen(cli)[0]
    assert set(row) == {"comparison_id", "platform", "platform_label", "base_round", "cur_round", "created_at",
                        "conclusion", "base", "cur", "control", "common_questions", "source_note"}
    assert set(row["base"]) == set(row["control"]["cur"]) == {"k", "n", "ci"}
    assert review("withdrawn") == 200 and seen(cli) == []


def test_retest_without_data_gives_reason(api):
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    op = api.login("op", "operator")
    r = api.post(f"/api/retest?product_id={PID}", headers=op)
    assert r.status_code == 409 and "还没有采集数据" in r.json()["detail"]
    assert api.post(f"/api/retest?product_id={PID}&platform=none", headers=op).status_code == 409
