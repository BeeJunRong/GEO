"""可进入统计的快照：打分、报表、诊断、复测对比统一从这里取，口径一致。

排除两类：空回答（验证码或超时，没采到）；对应问句已软删除。

轮次与重复：一次评测运行是一轮（collect_round），同一轮里同一问句问多次，用 repeat_idx 区分。
每次提问各存一行，不覆盖旧回答。早期快照没有 repeat_idx，按第 1 次处理。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from ..db import col
from .soft_delete import live

MANUAL = "manual_import"  # collect_method：由人在网页上问完，再录进来的（docs/27 §8）


SNAPSHOT_REPEAT_INDEX = "uq_eval_snapshots_repeat"


def ensure_snapshot_indexes() -> None:
    """新式快照必须满足重复采样唯一键；历史缺字段文档不参与该 partial index。"""
    col("eval_snapshots").create_index(
        [
            ("product_id", 1), ("question_set_version", 1), ("question_id", 1),
            ("platform", 1), ("collect_path", 1), ("collect_round", 1), ("repeat_idx", 1),
        ],
        unique=True,
        name=SNAPSHOT_REPEAT_INDEX,
        partialFilterExpression={
            "repeat_idx": {"$exists": True},
            "collect_round": {"$exists": True},
        },
    )


def round_filter(collect_round: int) -> Any:
    """按轮次过滤的查询条件；早期快照可能没有 collect_round，按第 1 轮处理。"""
    return {"$in": [1, None]} if collect_round == 1 else collect_round


def _rounds(query: dict[str, Any]) -> list[int]:
    return [s.get("collect_round") or 1 for s in col("eval_snapshots").find(query, {"collect_round": 1})]


def _half_rounds(version: str, platform: str, product_id: str) -> set[int]:
    """只采了一部分的轮次：采集任务（没有 kind）还没结束，或者中途取消了。往采完的一轮里补采后取消，那一轮仍算采完。"""
    status: dict[int, set[str]] = defaultdict(set)
    for j in col("collect_jobs").find({"question_set_version": version, "platform": platform, "product_id": product_id,
                                       "kind": None, "status": {"$ne": "pending"}}, {"collect_round": 1, "status": 1}):
        status[j["collect_round"]].add(j["status"])
    return {r for r, s in status.items() if s & {"queued", "running", "paused"} or s == {"cancelled"}}


def _with_answers(version: str, platform: str, product_id: str, include_sample: bool = False) -> set[int]:
    query: dict[str, Any] = {"question_set_version": version, "platform": platform, "product_id": product_id}
    if not include_sample:
        query["is_sample"] = {"$ne": True}
    return set(_rounds(live(query)))


def latest_round(version: str, platform: str, product_id: str, include_sample: bool = False) -> int | None:
    """最新的一轮；一条快照都没有时返回 None。只采了一部分的轮次先跳过，全都没采完时才用它。"""
    rounds = _with_answers(version, platform, product_id, include_sample)
    return max(rounds - _half_rounds(version, platform, product_id) or rounds, default=None)


def finished_rounds(version: str, platform: str, product_id: str) -> list[int]:
    """采完了的轮次，从早到晚。复测只比这些：拿只采了一部分的轮次去比，结论会错。"""
    return sorted(_with_answers(version, platform, product_id) - _half_rounds(version, platform, product_id))


def last_started(version: str, platform: str, product_id: str) -> tuple[int, datetime, datetime] | None:
    """采完的轮次里开始得最晚的一轮：(第几轮, 第一次提问的时间, 最后一次提问的时间)。"""
    times: dict[int, list[datetime]] = defaultdict(list)
    for s in col("eval_snapshots").find(live({"question_set_version": version, "platform": platform, "product_id": product_id, "is_sample": {"$ne": True}}),
                                        {"collect_round": 1, "collected_at": 1}):
        if isinstance(at := s.get("collected_at"), datetime):
            times[s.get("collect_round") or 1].append(at.replace(tzinfo=timezone.utc))
    done = finished_rounds(version, platform, product_id)
    return max(((r, min(t), max(t)) for r, t in times.items() if r in done), key=lambda x: x[1], default=None)


def is_manual(snapshot: dict[str, Any]) -> bool:
    return snapshot.get("collect_method") == MANUAL


def next_round(version: str, platform: str, product_id: str) -> int:
    """新一轮的编号。已软删的快照也算占用，避免编号重复。"""
    return max(_rounds({"question_set_version": version, "platform": platform,
                        "product_id": product_id}), default=0) + 1


def next_repeat_idx(question_id: str, version: str, platform: str, collect_round: int, product_id: str,
                    collect_path: str = "c_web") -> int:
    """该问句在本轮/通道的下一个重复序号，从 1 开始；兼容历史缺 collect_path 的快照。"""
    idx = [s.get("repeat_idx") or 1 for s in col("eval_snapshots").find(
        {"question_id": question_id, "question_set_version": version, "platform": platform,
         "collect_round": round_filter(collect_round), "product_id": product_id,
         "collect_path": {"$in": [collect_path, None]}}, {"repeat_idx": 1})]
    return max(idx, default=0) + 1


def valid_snapshots(query: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    """返回可统计的 [(快照, 问句)]。

    完全没有问句文档的历史快照保留为 ``(snapshot, None)"；但如果同 ID 问句只属于
    其他产品，必须排除，不能借用其他产品的问句或把快照误归为“不含品牌名”。
    """
    snaps = [s for s in col("eval_snapshots").find(live(query))
             if (s.get("raw_answer_full") or "").strip()]
    by_id: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for q in col("questions").find({"question_id": {"$in": [s.get("question_id") for s in snaps]}}):
        by_id[q["question_id"]].append(q)

    out: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for s in snaps:
        candidates = by_id.get(s.get("question_id"), [])
        docs = [q for q in candidates if q.get("product_id") in (s.get("product_id"), None)]
        exact_version = [q for q in docs if q.get("question_set_version") == s.get("question_set_version")]
        if exact_version:
            docs = exact_version
        elif not docs and candidates:
            # The question exists, but only outside this snapshot's product scope.
            continue
        alive = [q for q in docs if not q.get("deleted_at")]
        if alive:
            out.append((s, alive[0]))
        elif not candidates:
            # Preserve the legacy behavior only for a genuinely missing question.
            out.append((s, None))
        # Existing but soft-deleted/out-of-scope questions are excluded.
    return out


def is_brand_question(question: dict[str, Any] | None) -> bool:
    """问句本身含品牌名（回答几乎必然提及，不能计入自然提及率）。"""
    return bool((question or {}).get("contains_brand_word"))
