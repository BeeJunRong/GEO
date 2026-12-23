"""Structured, JSON-serializable report summary for the web first screen."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..stats import rate_summary
from ..utils.snapshots import is_brand_question
from .generator import _reliability, _stats


def _period(rows: list[dict[str, Any]]) -> str:
    days = sorted(str(r["snapshot"]["collected_at"])[:10] for r in rows if r["snapshot"].get("collected_at"))
    if not days:
        return "-"
    return days[0] if days[0] == days[-1] else f"{days[0]} – {days[-1]}"


def _group(rows: list[dict[str, Any]], question_count: int | None = None) -> dict[str, Any]:
    stats = _stats(rows)
    reliability = _reliability(rows)
    if question_count is None:
        question_count = len({r["snapshot"].get("question_id") for r in rows})
    return {
        "questions": question_count,
        "answers": reliability["n"],
        "rows": len(rows),
        "mention": rate_summary(reliability["k"], reliability["n"]),
        "mention_by_question": rate_summary(reliability["k_q"], reliability["n_q"]),
        "stability": reliability["stability"],
        "diagnostic_index": stats["avg_score"],
        "acc": {
            "score": stats["acc"], "supported": stats["n_sup"],
            "contradicted": stats["n_con"], "unverified": stats["n_unv"],
        },
    }


def build_summary(rows: list[dict[str, Any]], counts: dict[str, int], *,
                  run_id: str, product_id: str, version: str, platform: str,
                  collect_path: str, collect_round: int) -> dict[str, Any]:
    """Build aggregate data only; raw answers stay out of the web summary payload."""
    natural = [r for r in rows if not is_brand_question(r["question"])]
    branded = [r for r in rows if is_brand_question(r["question"])]
    intent_groups: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for row in rows:
        question = row["question"] or {}
        key = (str(question.get("intent_layer") or "未标注"), is_brand_question(question))
        intent_groups.setdefault(key, []).append(row)
    intent_layers = []
    for (layer, branded_flag), group in sorted(intent_groups.items()):
        intent_layers.append({
            "layer": layer, "branded": branded_flag, **_group(group),
        })
    return {
        "run_id": run_id,
        "product_id": product_id,
        "version": version,
        "platform": platform,
        "collect_path": collect_path,
        "collect_round": collect_round,
        "period": _period(rows),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "natural": _group(natural, counts.get("natural", 0)),
        "branded": _group(branded, counts.get("branded", 0)),
        "intent_layers": intent_layers,
    }
