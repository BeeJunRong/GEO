"""Intent-layer scoring configuration and normalization.

The original r4 metrics are kept intact. A layer only changes which metrics are
applicable and how their weights are normalized; it does not change how a metric
itself is calculated.
"""
from __future__ import annotations

from typing import Any

METRICS = ("mention", "rank_pr", "recommend", "acc")
GLOBAL_WEIGHTS = {"mention": 0.35, "rank_pr": 0.25, "recommend": 0.25, "acc": 0.15}

# Zero-weight metrics are represented by absence from this mapping and become N/A.
LAYER_WEIGHTS = {
    "A": {"mention": 0.55, "rank_pr": 0.30, "recommend": 0.15},
    "B": {"mention": 0.35, "rank_pr": 0.35, "recommend": 0.20, "acc": 0.10},
    "C": {"mention": 0.30, "rank_pr": 0.45, "recommend": 0.25},
    "D": {"mention": 0.30, "rank_pr": 0.30, "recommend": 0.25, "acc": 0.15},
    "E": {"mention": 0.15, "recommend": 0.50, "acc": 0.35},
    "G": {"recommend": 0.30, "acc": 0.70},
}

# Each inner tuple is a group of alternative metrics; at least one must be valid.
CORE_REQUIREMENTS = {
    "A": (("mention",),),
    "B": (("mention",),),
    "C": (("rank_pr",),),
    "D": (("mention", "acc"),),
    "E": (("recommend", "acc"),),
    "G": (("acc",),),
}

# F is deliberately absent: it is reported as a separate common-sense baseline.
BUSINESS_WEIGHTS = {"A": 0.12, "B": 0.16, "C": 0.20, "D": 0.16, "E": 0.14, "G": 0.12}


def layer_config(intent_layer: str | None) -> dict[str, Any]:
    """Return weights, N/A metrics, and the scoring scope for a question layer."""
    if intent_layer == "F":
        return {"weights": GLOBAL_WEIGHTS, "na_metrics": set(), "scope": "common_sense_baseline"}
    weights = LAYER_WEIGHTS.get(intent_layer or "")
    if weights is not None:
        return {"weights": weights, "na_metrics": set(METRICS) - set(weights), "scope": "layered"}
    # Legacy/direct callers without a layer retain the original global weights.
    return {"weights": GLOBAL_WEIGHTS, "na_metrics": set(), "scope": "global"}


def normalize_layer_score(dims: dict[str, Any], intent_layer: str | None) -> dict[str, Any]:
    """Normalize valid dimensions and enforce core-metric coverage.

    N/A dimensions never enter the denominator. An unavailable core metric makes
    a layered score insufficient instead of allowing a misleading high score.
    """
    cfg = layer_config(intent_layer)
    weights = cfg["weights"]
    valid = {
        name for name, dim in dims.items()
        if dim.get("status", "ok") == "ok"
        and dim.get("weight", 0) > 0
        and dim.get("score") is not None
    }
    wsum = sum(dims[name]["weight"] for name in valid)
    total = round(sum(dims[name]["score"] * dims[name]["weight"] for name in valid) / wsum, 4) if wsum else None
    total_weight = sum(weights.values())
    coverage = round(wsum / total_weight, 4) if total_weight else None
    scope = cfg["scope"]

    missing: list[str] = []
    for group in CORE_REQUIREMENTS.get(intent_layer or "", ()):
        if not any(metric in valid for metric in group):
            missing.append("+".join(group))

    if scope == "common_sense_baseline":
        return {
            "total_score": total, "layer_score": None, "score_scope": scope,
            "score_status": "baseline_only", "coverage": coverage, "core_missing": missing,
        }
    if scope == "layered" and (missing or total is None):
        return {
            "total_score": None, "layer_score": None, "score_scope": scope,
            "score_status": "insufficient_data", "coverage": coverage, "core_missing": missing,
        }
    return {
        "total_score": total, "layer_score": total, "score_scope": scope,
        "score_status": "ok" if total is not None else "insufficient_data",
        "coverage": coverage, "core_missing": missing,
    }


def apply_layer(dims: dict[str, Any], intent_layer: str | None) -> dict[str, Any]:
    """测好的指标不动，按这一层重新分配权重。返回分数文档里要换掉的字段。"""
    weights = layer_config(intent_layer)["weights"]
    dims = {k: {**d, "weight": weights.get(k, 0.0), "status": "ok" if k in weights else "n/a"} for k, d in dims.items()}
    return {"intent_layer": intent_layer, "layer_weights": weights, "dimensions": dims, **normalize_layer_score(dims, intent_layer)}
