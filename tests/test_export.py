"""原始数据导出：独立复算脚本读导出文件，算出的数要和系统报表一致。"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.questions.ai_gen import batch_add, confirm
from geo.report import generator
from geo.report.client import generate_client_report

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("recompute", ROOT / "tools" / "recompute_visibility.py")
recompute = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recompute)

PID, NAMES, EXCLUDE = "p-synthetic", ["星澜", "XINGLAN"], ["星澜湾"]
URL = f"/api/export/raw?product_id={PID}"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    with TestClient(app) as c:
        def login(name, role, products=(PID,)):
            col("users").insert_one({"user_id": name, "username": name, "password_hash": hash_password("pw"),
                                     "role": role, "products": list(products)})
            token = c.post("/api/auth/login", json={"username": name, "password": "pw"}).json()["token"]
            return {"Authorization": f"Bearer {token}"}
        c.login = login
        yield c


@pytest.fixture()
def seeded():
    """合成回答入库，另加几条不该进统计的：没采到、示例、别的平台、别的轮次、已删问句。"""
    data = recompute.load_rows(ROOT / "tests" / "data" / "visibility_synthetic.jsonl")
    col("products").insert_one({"product_id": PID, "name": "星澜",
                                "match": {"names": ["星澜"], "aliases": ["XINGLAN"], "exclude": EXCLUDE}})
    texts = list(dict.fromkeys(r["questionText"] for r in data))
    batch_add(items=texts + ["这个问题后来删掉了要不要紧"], product_id=PID)
    confirm(product_id=PID)
    ids = {q["text"]: q["question_id"] for q in col("questions").find({"product_id": PID})}
    gone = ids.pop("这个问题后来删掉了要不要紧")
    col("questions").update_one({"question_id": gone}, {"$set": {"deleted_at": datetime.now(timezone.utc)}})

    def add(i, qid, answer, **kw):
        col("eval_snapshots").insert_one({
            "_id": f"s{i}", "question_id": qid, "question_set_version": "formal", "product_id": PID,
            "platform": "doubao", "collect_round": 2, "collect_path": "c_web", "scoring_eligible": True,
            "is_sample": False, "model_or_product_version": "合成", "raw_answer_full": answer, "repeat_idx": 1,
            "cited_urls": ["https://a.example/1"], "collected_at": datetime(2026, 12, 20, 4),
            "collect_method": "synthetic", **kw})
    for i, r in enumerate(data):
        add(i, ids[r["questionText"]], r["answerText"])
    first = next(iter(ids.values()))
    add("empty", first, "  ")
    add("sample", first, "星澜", is_sample=True)
    add("other", first, "星澜", platform="deepseek_api", collect_path="official_api")
    add("round1", first, "星澜", collect_round=1)
    add("deleted", gone, "星澜")
    return data


def test_recompute_from_export_matches_report(api, seeded, tmp_path):
    r = api.get(URL, headers=api.login("op", "operator"))
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    path = tmp_path / "raw.jsonl"
    path.write_bytes(r.content)
    rows = recompute.load_rows(path)
    assert len(rows) == len(seeded)

    free, _ = recompute.split(rows, NAMES, EXCLUDE)
    ref = recompute.summarize(free, NAMES, EXCLUDE, times=50)
    generate_client_report("formal", "doubao", product_id=PID)
    mine = col("report_runs").find_one({"audience": "client"})["summary"]
    assert mine["k"] > 0
    assert {k: mine[k] for k in ("k", "n", "k_q", "n_q")} == {k: ref[k] for k in ("k", "n", "k_q", "n_q")}


def test_rows_carry_full_answer_and_context(api, seeded):
    rows = [json.loads(x) for x in api.get(URL, headers=api.login("op", "operator")).text.splitlines()]
    one = next(r for r in rows if r["snapshotId"] == "s0")
    assert one["answerText"] == seeded[0]["answerText"] and one["questionText"] == seeded[0]["questionText"]
    assert (one["engine"], one["channel"], one["round"], one["repeat"]) == ("doubao", "c_web", 2, 1)
    assert one["citedUrls"] == ["https://a.example/1"] and one["model"] == "合成"
    assert one["collectedAt"] == "2026-12-20T04:00:00+00:00" and one["containsBrandWord"] is False


def test_choose_platform_and_round(api, seeded):
    op = api.login("op", "operator")

    def ids(extra):
        return [json.loads(x)["snapshotId"] for x in api.get(URL + extra, headers=op).text.splitlines()]
    assert ids("&platform=deepseek_api") == ["sother"] and ids("&collect_round=1") == ["sround1"]


def test_export_permissions_and_audit(api, seeded):
    assert api.get(URL).status_code == 401
    for role in ("client", "editor", "annotator", "fact_reviewer"):
        assert api.get(URL, headers=api.login(role, role)).status_code == 403
    assert api.get(URL, headers=api.login("op2", "operator", products=["p-other"])).status_code == 403
    assert col("audit_logs").count_documents({"action": "export_raw"}) == 0
    assert api.get(URL, headers=api.login("adm", "admin")).status_code == 200
    log = col("audit_logs").find_one({"action": "export_raw"})
    assert log["actor"]["username"] == "adm" and log["detail"]["rows"] == len(seeded)


def test_nothing_to_export(api):
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    op = api.login("op", "operator")
    r = api.get(URL, headers=op)
    assert r.status_code == 404 and "没有可导出的回答" in r.json()["detail"]
    assert api.get(URL + "&platform=none", headers=op).status_code == 422
