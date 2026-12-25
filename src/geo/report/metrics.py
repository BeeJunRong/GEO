"""每家 AI 每一轮的几个数：提到率、首位率、推荐率、口气、综合分。docs/31 §2.1。

算一次存进 metric_snapshots，走势、日报、周报和月报都读它。回答、打分或题目变了，下次读的时候自动重算。
只算不含品牌名的问题，和内部报表的主指标是同一批回答。
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from ..collector.platforms import PLATFORMS, channel_of, hide_when_empty, platform_label
from ..db import col
from ..scoring.engine import RULE_VERSION
from ..scoring.persist import unmeasured
from ..utils.snapshots import finished_rounds, is_brand_question, is_manual, latest_round, round_filter, valid_snapshots
from ..utils.stats import mean_score, wilson
from .generator import RECOMMENDED

SHAPE = 2  # 存的内容改了就加一，旧的会重算


def scope_of(version: str, platform: str, collect_round: int, product_id: str) -> dict[str, Any]:
    """一家 AI 一轮里能统计的回答，范围和报表一样。"""
    return {"question_set_version": version, "platform": platform, "collect_round": round_filter(collect_round),
            "collect_path": channel_of(platform), "scoring_eligible": True, "is_sample": {"$ne": True}, "product_id": product_id}


def rows_of(version: str, platform: str, collect_round: int, product_id: str) -> list[dict[str, Any]]:
    """[{question, snapshot, score}]，score 没有时是 None。"""
    pairs = valid_snapshots(scope_of(version, platform, collect_round, product_id))
    scores = {s["snapshot_id"]: s for s in col("scores").find(
        {"snapshot_id": {"$in": [s["_id"] for s, _ in pairs]}, "rule_version": RULE_VERSION})}
    return [{"snapshot": s, "question": q, "score": scores.get(s["_id"])} for s, q in pairs]


def _rate(hits: list[bool]) -> dict[str, Any]:
    return {"k": sum(hits), "n": len(hits), "ci": wilson(sum(hits), len(hits))}


def metric_samples(rows: list[dict[str, Any]], metric: str) -> list[tuple[dict[str, Any], bool]]:
    """看板数字与下钻共用同一个有效样本集合。"""
    samples = []
    for row in rows:
        q = row["question"] or {}
        if not row["score"] or is_brand_question(q) or q.get("strategy", "natural") != "natural":
            continue
        d = row["score"]["dimensions"]
        if metric == "mention":
            samples.append((row, bool((d.get("mention") or {}).get("score"))))
        elif metric == "first" and "rank_pr" in d:
            samples.append((row, d["rank_pr"].get("rank") == 1))
        elif metric == "recommend" and (category := (d.get("recommend") or {}).get("category")):
            samples.append((row, category in RECOMMENDED))
    return samples


def measure(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """纯计算。没测到的不算进那一项的 n，不当成没有。"""
    rows = [r for r in rows if r["score"] and not is_brand_question(r["question"])]
    by_strategy = {key: _rate([bool((r["score"]["dimensions"].get("mention") or {}).get("score"))
                               for r in rows if (r["question"] or {}).get("strategy", "natural") == key])
                   for key in ("natural", "scenario", "structured")}
    samples = metric_samples(rows, "mention")
    rows = [r for r, _ in samples]
    dims = [r["score"]["dimensions"] for r in rows]
    hit = [value for _, value in samples]
    category = [(d.get("recommend") or {}).get("category") for d in dims]
    said = Counter("good" if c in RECOMMENDED else "bad" if c == "negative" else "neutral"
                   for h, c in zip(hit, category) if h and c)
    layers: dict[str, list[bool]] = defaultdict(list)
    questions: dict[str, list[bool]] = defaultdict(list)
    for r, h in zip(rows, hit):
        layers[(r["question"] or {}).get("intent_layer") or "-"].append(h)
        questions[r["snapshot"]["question_id"]].append(h)
    return {
        "mention": _rate(hit), "by_strategy": by_strategy,
        "first": _rate([value for _, value in metric_samples(rows, "first")]),
        "recommend": _rate([value for _, value in metric_samples(rows, "recommend")]),
        "tone": {k: said[k] for k in ("good", "neutral", "bad")},
        "score": mean_score([(h, None if unmeasured(r["score"]) else r["score"]["total_score"]) for r, h in zip(rows, hit)]),
        "unmeasured": sum(unmeasured(r["score"]) for r in rows),
        "layers": {k: _rate(v) for k, v in sorted(layers.items())},
        "questions": {k: [sum(v), len(v)] for k, v in questions.items()},
    }


def _mark(version: str, platform: str, collect_round: int, product_id: str) -> str:
    """回答、打分、题目的指纹。变了就要重算。"""
    snaps = [(str(s["_id"]), str(s.get("collected_at"))) for s in col("eval_snapshots").find(
        {**scope_of(version, platform, collect_round, product_id), "deleted_at": None}, {"collected_at": 1})]
    last = next(iter(col("scores").find({"product_id": product_id, "platform": platform, "rule_version": RULE_VERSION},
                                        {"computed_at": 1}).sort("computed_at", -1).limit(1)), {})
    asked = [(q["question_id"], q.get("question_set_version"), bool(q.get("contains_brand_word")), q.get("intent_layer"), q.get("strategy"), bool(q.get("deleted_at")))
             for q in col("questions").find({"product_id": {"$in": [product_id, None]}})]
    scored = col("scores").count_documents({"product_id": product_id, "platform": platform, "rule_version": RULE_VERSION})
    parts = [SHAPE, RULE_VERSION, sorted(snaps), str(last.get("computed_at")), scored, sorted(asked, key=str)]
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def round_metrics(version: str, platform: str, collect_round: int, product_id: str) -> dict[str, Any]:
    """一轮的数。存过、没变的直接用；有回答但还没打分时，mention.n 是 0。"""
    key = f"{product_id}:{version}:{platform}:{collect_round}"
    mark = _mark(version, platform, collect_round, product_id)
    if (old := col("metric_snapshots").find_one({"_id": key})) and old["mark"] == mark:
        return {k: v for k, v in old.items() if k not in ("_id", "mark")}
    rows = rows_of(version, platform, collect_round, product_id)
    times = [t for r in rows if isinstance(t := r["snapshot"].get("collected_at"), datetime)]
    doc = {"product_id": product_id, "question_set_version": version, "platform": platform, "collect_round": collect_round,
           "answers": len(rows), "manual": any(is_manual(r["snapshot"]) for r in rows),
           "started_at": min(times, default=None), "ended_at": max(times, default=None),
           **measure(rows), "computed_at": datetime.now(timezone.utc)}
    col("metric_snapshots").replace_one({"_id": key}, {"_id": key, "mark": mark, **doc}, upsert=True)
    return doc


def visibility(version: str, product_id: str, *, common: bool = False) -> dict[str, Any]:
    """每家 AI 采完的各轮，从早到晚。没有数据的平台也列出来，写明是没采过还是没采完；手动导入的、接口还没用过的，没有数据就不列。"""
    out = []
    for p in PLATFORMS:
        rounds = [round_metrics(version, p, r, product_id) for r in finished_rounds(version, p, product_id)]
        if rounds:
            jobs = col("collect_jobs").find({"product_id": product_id, "platform": p,
                                             "question_set_version": version, "collect_round": {"$in": [r["collect_round"] for r in rounds]}},
                                            {"collect_round": 1, "scope": 1}).sort("created_at", 1)
            scopes = {}
            for job in jobs:
                scopes.setdefault(job["collect_round"], job.get("scope") or "unknown")
            for r in rounds:
                r["scope"] = "manual" if r["manual"] else scopes.get(r["collect_round"], "unknown")
            if common:
                ids = set.intersection(*(set(r["questions"]) for r in rounds))
                for r in rounds:
                    selected = [x for x in rows_of(version, p, r["collect_round"], product_id)
                                if x["snapshot"]["question_id"] in ids]
                    r.update(measure(selected))
        state = "ok" if rounds else "partial" if latest_round(version, p, product_id) else "none"
        if hide_when_empty(p) and state == "none":
            continue
        out.append({"platform": p, "label": platform_label(p), "state": state,
                    "rounds": [{k: v for k, v in r.items() if k not in ("questions", "product_id", "question_set_version", "platform")} for r in rounds]})
    return {"platforms": out}
