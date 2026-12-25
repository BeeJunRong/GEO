"""Layer-specific weights, N/A handling, and core-metric coverage."""
from __future__ import annotations

import pytest

from geo.scoring.layers import normalize_layer_score


def dim(score: float, weight: float, status: str = "ok") -> dict:
    return {"score": score, "weight": weight, "status": status}


def test_layer_a_excludes_na_acc_and_normalizes() -> None:
    dims = {
        "mention": dim(1.0, 0.55),
        "rank_pr": dim(0.5, 0.30),
        "recommend": dim(0.7, 0.15),
        "acc": dim(1.0, 0.0, "n/a"),
    }
    result = normalize_layer_score(dims, "A")
    assert result["layer_score"] == pytest.approx(0.805)
    assert result["total_score"] == pytest.approx(0.805)
    assert result["score_status"] == "ok"
    assert result["coverage"] == pytest.approx(1.0)


def test_g_requires_acc_for_a_valid_layer_score() -> None:
    result = normalize_layer_score({"recommend": dim(0.5, 0.30)}, "G")
    assert result["layer_score"] is None
    assert result["total_score"] is None
    assert result["score_status"] == "insufficient_data"
    assert result["core_missing"] == ["acc"]


def test_g_acc_and_rs_normalization() -> None:
    result = normalize_layer_score({
        "recommend": dim(0.5, 0.30),
        "acc": dim(0.75, 0.70),
    }, "G")
    assert result["layer_score"] == pytest.approx(0.675)
    assert result["score_status"] == "ok"


def test_f_is_a_separate_baseline_not_a_layer_score() -> None:
    result = normalize_layer_score({
        "mention": dim(1.0, 0.35),
        "rank_pr": dim(0.5, 0.25),
        "recommend": dim(0.7, 0.25),
        "acc": dim(0.8, 0.15),
    }, "F")
    assert result["score_scope"] == "common_sense_baseline"
    assert result["score_status"] == "baseline_only"
    assert result["layer_score"] is None
    assert result["total_score"] == pytest.approx(0.77)


def test_legacy_call_keeps_global_weights() -> None:
    result = normalize_layer_score({
        "mention": dim(1.0, 0.35),
        "rank_pr": dim(0.5, 0.25),
        "recommend": dim(0.7, 0.25),
        "acc": dim(0.8, 0.15),
    }, None)
    assert result["score_scope"] == "global"
    assert result["layer_score"] == pytest.approx(0.77)


def test_c_pr_is_a_core_metric() -> None:
    result = normalize_layer_score({
        "mention": dim(1.0, 0.30),
        "recommend": dim(0.7, 0.25),
    }, "C")
    assert result["layer_score"] is None
    assert result["score_status"] == "insufficient_data"
    assert result["core_missing"] == ["rank_pr"]
