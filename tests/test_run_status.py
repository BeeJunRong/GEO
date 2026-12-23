"""运行状态不能把部分采集或打分失败伪装成完全成功。"""
from __future__ import annotations

from geo.db import col
from geo.pipeline import run as pipeline

PID = "p-run-status"


def _product() -> None:
    col("products").insert_one({"product_id": PID, "name": "测试品牌", "status": "active"})


def _run_with_collection(monkeypatch, results: list[dict]) -> dict:
    _product()
    monkeypatch.setattr(pipeline, "collect_now", lambda *args, **kwargs: results)
    return pipeline.run_pipeline(
        product_id=PID, do_score=False, do_diagnose=False, do_report=False,
    )


def test_collection_failure_marks_run_partial_failed(monkeypatch) -> None:
    result = _run_with_collection(monkeypatch, [
        {"question_id": "q-ok", "ok": True},
        {"question_id": "q-fail", "ok": False, "error": "captcha_unresolved_skipped"},
    ])

    assert result["status"] == "partial_failed"
    run = col("eval_runs").find_one({"eval_run_id": result["eval_run_id"]})
    assert run["status"] == "partial_failed"
    assert len(run["collect_failures"]) == 1


def test_scoring_rejection_marks_run_partial_failed(monkeypatch) -> None:
    _product()
    monkeypatch.setattr(pipeline, "_score_step", lambda *args, **kwargs: {
        "scored": 0, "trace_invalid": 1, "path_rejected": 0,
    })
    result = pipeline.run_pipeline(
        product_id=PID, do_collect=False, do_diagnose=False, do_report=False,
    )
    assert result["status"] == "partial_failed"
    run = col("eval_runs").find_one({"eval_run_id": result["eval_run_id"]})
    assert run["status"] == "partial_failed"
    assert run["score_summary"]["trace_invalid"] == 1


def test_successful_collection_marks_run_finished(monkeypatch) -> None:
    result = _run_with_collection(monkeypatch, [{"question_id": "q-ok", "ok": True}])
    assert result["status"] == "finished"
    run = col("eval_runs").find_one({"eval_run_id": result["eval_run_id"]})
    assert run["status"] == "finished"
