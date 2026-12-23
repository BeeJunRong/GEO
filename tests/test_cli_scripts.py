"""README 里教的命令要能照着跑：默认题库就是入库的那一份，出错时打印原因，不是一堆报错。"""
from __future__ import annotations

import runpy
import sys
from datetime import datetime
from pathlib import Path

import pytest

from geo.collector import doubao
from geo.config import Settings
from geo.db import col
from geo.report import generator

ROOT = Path(__file__).resolve().parents[1]
PID = "p-huawei-phone"  # 自带题库所属的示例产品


@pytest.fixture()
def run(monkeypatch, capsys, tmp_path):
    """按命令行的方式跑一个脚本，返回 (退出码, 打印的内容)。"""
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(doubao, "has_browser", lambda: True)  # README 里先装浏览器，再采豆包
    col("products").insert_one({"product_id": PID, "name": "华为手机", "match": {"names": ["华为手机", "华为"]}})

    def go(name, *args):
        monkeypatch.setattr(sys, "argv", [name, *args])
        code = 0
        try:
            runpy.run_path(str(ROOT / "scripts" / name), run_name="__main__")
        except SystemExit as exc:
            code = exc.code
        return code, capsys.readouterr().out + (code if isinstance(code, str) else "")
    return go


def test_readme_steps_find_the_seeded_questions(run):
    assert run("seed_questions.py")[0] == 0
    code, out = run("run_collect.py", "--product", PID)  # 没人确认，只看预估
    assert code == 1 and "30 题" in out and "没有确认" in out
    code, out = run("run_pipeline.py", "--product", PID)
    assert code and "没有确认" in str(out)
    assert run("seed_sample_demo.py")[0] == 0
    code, out = run("generate_report.py", "--product", PID, "--include-sample")
    assert code == 0
    html = next((generator.REPORT_DIR).glob("*.html")).read_text(encoding="utf-8")
    assert "示例" in html and "拍照" in html


def test_collect_only_questions_without_the_brand(run, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")  # 没有密钥时不给看预估，直接说没填
    run("seed_questions.py")
    args = ("run_collect.py", "--product", PID, "--platform", "deepseek_api", "--scope", "no_brand")
    n = col("questions").count_documents({"product_id": PID, "contains_brand_word": {"$ne": True}})
    assert 0 < n < 30 and f"{n} 题" in run(*args)[1]


def test_inspect_needs_confirmation(run):
    code, out = run("run_collect.py", "--inspect")
    assert code == 1 and "没有确认" in out


def test_run_score_scores_again_after_the_brand_changes(run):
    """和流水线用同一套判断：改了别名就要重新打。"""
    col("eval_snapshots").insert_one({
        "_id": "s1", "question_id": "q1", "question_set_version": "formal", "platform": "doubao", "collect_round": 1,
        "collect_path": "c_web", "scoring_eligible": True, "raw_answer_full": "可以试试 XINGLAN 面霜。", "cited_urls": [],
        "collected_at": datetime(2026, 12, 21), "collect_method": "t", "model_or_product_version": "x", "product_id": "p-x"})
    col("products").insert_one({"product_id": "p-x", "name": "星澜", "match": {"names": ["星澜"]}})

    def mentioned():
        assert run("run_score.py", "--product", "p-x")[0] == 0
        return col("scores").find_one({"snapshot_id": "s1"})["dimensions"]["mention"]["score"]
    assert mentioned() == 0
    col("products").update_one({"product_id": "p-x"}, {"$set": {"match.aliases": ["XINGLAN"]}})
    assert mentioned() == 1


def test_write_for_all_gaps_takes_only_the_latest_diagnosis(run, monkeypatch):
    """以前每次诊断的缺口都留着，不能把旧的也写一遍；早期没记第几次的照样能写。"""
    scope = {"question_set_version": "formal", "platform": "doubao", "product_id": "p-x"}
    written = []
    monkeypatch.setattr("geo.content.generator.generate_for_gap",
                        lambda gap_id, *a, **k: written.append(gap_id) or {"status": "approved"})

    def write_all():
        written.clear()
        assert "共 1" in run("generate_content.py", "--product", "p-x", "--all")[1]
        return written
    col("gap_reports").insert_many([{**scope, "report_id": "g0", "diagnose_number": None},
                                    {**scope, "report_id": "g1", "diagnose_number": 1},
                                    {**scope, "report_id": "g2", "diagnose_number": 2},
                                    {**scope, "report_id": "g3", "diagnose_number": 2, "deleted_at": datetime(2026, 12, 21)}])
    assert write_all() == ["g0"]
    col("diagnose_runs").insert_many([{**scope, "diagnose_number": n, "status": s}
                                      for n, s in ((1, "finished"), (2, "finished"), (3, "failed"))])
    assert write_all() == ["g2"]


@pytest.mark.parametrize("env, want", [("en", "en"), ("", "zh"), (None, "zh")])
def test_report_language_in_env_wins(monkeypatch, env, want):
    if env is None:
        monkeypatch.delenv("REPORT_LANGUAGE", raising=False)
    else:
        monkeypatch.setenv("REPORT_LANGUAGE", env)
    monkeypatch.setattr("geo.config._load_env", lambda: None)
    assert Settings.from_yaml().report_language == want
