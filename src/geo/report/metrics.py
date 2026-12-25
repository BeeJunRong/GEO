"""每家 AI 每一轮的几个数：提到率、首位率、推荐率、口气、综合分。docs/31 §2.1。

算一次存进 metric_snapshots，走势、日报、周报和月报都读它。回答、打分或题目变了，下次读的时候自动重算。
主指标只算不含品牌名的自然原题，和内部报表的主指标是同一批回答；消费者场景、结构化提问单独出数。
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from ..analysis.compare import MIN_ANSWERS, compare_rounds
from ..collector.platforms import PLATFORMS, channel_of, hide_when_empty, platform_label
from ..db import col
from ..scoring.engine import RULE_VERSION
from ..scoring.persist import unmeasured
from ..utils.snapshots import (STRATEGIES, finished_rounds, group_of, is_brand_question, is_core, is_manual, latest_round, round_filter,
                               same_questions, valid_snapshots)
from ..utils.soft_delete import live
from ..utils.stats import mean_score, wilson
from .generator import RECOMMENDED
from .sources import source_change

SHAPE = 3  # 存的内容改了就加一，旧的会重算
LOOK_BACK = 8  # 按题看时往回找几轮；这几轮里没有全量的，一直找到最近一次全量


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
        if not row["score"] or not is_core(row["question"]):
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
                               for r in rows if group_of(r["question"]) == key])
                   for key in STRATEGIES}
    every: dict[str, list[bool]] = defaultdict(list)  # 各种问法都在内，选题矩阵按题看时用
    for r in rows:
        every[r["snapshot"]["question_id"]].append(bool((r["score"]["dimensions"].get("mention") or {}).get("score")))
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
        "asked_questions": {k: [sum(v), len(v)] for k, v in every.items()},
    }


def _mark(version: str, platform: str, collect_round: int, product_id: str) -> str:
    """回答、打分、题目的指纹。变了就要重算。"""
    snaps = [(str(s["_id"]), str(s.get("collected_at"))) for s in col("eval_snapshots").find(
        {**scope_of(version, platform, collect_round, product_id), "deleted_at": None}, {"collected_at": 1})]
    last = next(iter(col("scores").find({"product_id": product_id, "platform": platform, "rule_version": RULE_VERSION},
                                        {"computed_at": 1}).sort("computed_at", -1).limit(1)), {})
    asked = [(q["question_id"], q.get("question_set_version"), bool(q.get("contains_brand_word")), q.get("intent_layer"), q.get("strategy"), q.get("text"), bool(q.get("deleted_at")))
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


INNER = ("questions", "asked_questions", "product_id", "question_set_version", "platform")  # 只给后端用，不往页面上送


def common_rows(version: str, platform: str, product_id: str, rounds: list[int]) -> dict[int, list[dict[str, Any]]]:
    """这几轮都问过、问法也没改过的题，各轮的回答。看板和下钻都从这里取，分子分母才对得上。"""
    rows = {r: rows_of(version, platform, r, product_id) for r in rounds}
    ids = same_questions(*([(r["snapshot"], r["question"]) for r in group if not is_brand_question(r["question"])] for group in rows.values()))
    return {r: [x for x in group if x["snapshot"]["question_id"] in ids] for r, group in rows.items()}


def _jobs(version: str, platform: str, product_id: str) -> dict[int, dict[str, Any]]:
    """每一轮问的是哪些题、每题几次、打算问多少次。补采过的合起来算；取消的不算。"""
    out: dict[int, dict[str, Any]] = {}
    for j in col("collect_jobs").find({"product_id": product_id, "platform": platform, "question_set_version": version, "kind": None,
                                       "status": {"$in": ["done", "failed"]}}).sort("created_at", 1):
        one = out.setdefault(j["collect_round"], {"scope": j.get("scope") or "unknown", "repeats": j.get("repeats"), "planned": 0})
        one["planned"] += j.get("total") or 0
    return out


def scopes_of(version: str, platform: str, product_id: str) -> dict[int, str]:
    """每一轮问的是哪些题。没有任务记录的早期轮次问的都是全部题，按 standard 算；人工录入的可能只填了几道，单独算一种。"""
    out = {r: "standard" if j["scope"] == "unknown" else j["scope"] for r, j in _jobs(version, platform, product_id).items()}
    by_hand = {"product_id": product_id, "platform": platform, "question_set_version": version, "manual": True, "status": {"$in": ["done", "failed"]}}
    return {**out, **{j["collect_round"]: "manual" for j in col("collect_jobs").find(by_hand, {"collect_round": 1})}}


def rounds_to_read(version: str, platform: str, product_id: str) -> list[int]:
    """按题看时要读哪几轮，从近到远。最近一轮可能只问了重点题，或者人工只填了几道，别的题要往回找最近一次问的。"""
    wanted = {q["question_id"] for q in col("questions").find(live({"product_id": product_id, "question_set_version": version, "frozen": True}), {"question_id": 1})}
    done, scopes = finished_rounds(version, platform, product_id), scopes_of(version, platform, product_id)
    full = max((r for r in done if scopes.get(r, "standard") == "standard"), default=None)
    out: list[int] = []
    for i, r in enumerate(reversed(done)):
        if i >= LOOK_BACK and (full is None or r < full):
            break
        asked = {s["question_id"] for s in col("eval_snapshots").find(live(scope_of(version, platform, r, product_id)), {"question_id": 1})}
        if not out or asked & wanted:
            out.append(r)
        wanted -= asked
        if not wanted:
            break
    return out


def latest_by_question(version: str, platform: str, product_id: str) -> dict[str, list[int]]:
    """每道题最近一次问的结果：{问题: [提到几次, 问了几次]}。"""
    out: dict[str, list[int]] = {}
    for r in rounds_to_read(version, platform, product_id):
        out = {**round_metrics(version, platform, r, product_id)["asked_questions"], **out}
    return out


def visibility(version: str, product_id: str, *, common: bool = False, platform: str | None = None, rounds: list[int] | None = None) -> dict[str, Any]:
    """每家 AI 采完的各轮，从早到晚。没有数据的平台也列出来，写明是没采过还是没采完；手动导入的、接口还没用过的，没有数据就不列。

    一条回答都没采到的那一轮也列出来，提到率没有数，完成度是 0。common=True 时只留各轮共同的题；platform 和 rounds 指定比哪几轮。
    """
    out = []
    for p in PLATFORMS:
        jobs = _jobs(version, p, product_id)
        done = [round_metrics(version, p, r, product_id) for r in finished_rounds(version, p, product_id)]
        extra: dict[str, Any] = {}
        if common:
            if p == platform and rounds:
                done = [r for r in done if r["collect_round"] in rounds]
            shared = common_rows(version, p, product_id, [r["collect_round"] for r in done])
            done = [{**r, "answers": len(shared[r["collect_round"]]), **measure(shared[r["collect_round"]])} for r in done]
            extra["common_questions"] = len({x["snapshot"]["question_id"] for group in shared.values() for x in group})
        else:
            got = {r["collect_round"] for r in done}
            done += [{"collect_round": n, "answers": 0, "manual": False, "started_at": None, "ended_at": None, **measure([])}
                     for n, j in jobs.items() if n not in got and j["planned"] and not rows_of(version, p, n, product_id)]
            done.sort(key=lambda r: r["collect_round"])
        for r in done:
            job = jobs.get(r["collect_round"], {})
            r["scope"] = "manual" if r["manual"] else job.get("scope", "unknown")
            r["repeats"], r["few"] = job.get("repeats"), 0 < r["mention"]["n"] < MIN_ANSWERS
            planned = job.get("planned")
            r["completion"] = {"planned": planned, "answers": r["answers"], "failed": max(0, planned - r["answers"])} if planned and not common else None
        state = "ok" if done else "partial" if latest_round(version, p, product_id) else "none"
        if hide_when_empty(p) and state == "none":
            continue
        out.append({"platform": p, "label": platform_label(p), "state": state, **extra,
                    "rounds": [{k: v for k, v in r.items() if k not in INNER} for r in done]})
    return {"platforms": out}


def samples(version: str, product_id: str, platform: str, collect_round: int, metric: str, *, common: bool = False, rounds: list[int] | None = None) -> dict[str, Any]:
    """一个数是由哪几条回答算出来的。rounds 不填时，共同题按全部轮次取。"""
    if common:
        wanted = sorted({collect_round, *(rounds or finished_rounds(version, platform, product_id))})
        rows = common_rows(version, platform, product_id, wanted)[collect_round]
    else:
        rows = rows_of(version, platform, collect_round, product_id)
    pairs = metric_samples(rows, metric)
    return {"n": len(pairs), "k": sum(hit for _, hit in pairs),
            "items": [{"id": str(r["snapshot"]["_id"]), "hit": hit, "question": (r["question"] or {}).get("text") or r["snapshot"]["question_id"],
                       "repeat": r["snapshot"].get("repeat_idx", 1), "collected_at": r["snapshot"].get("collected_at")} for r, hit in pairs]}


def pair(version: str, product_id: str, platform: str, base: int, cur: int) -> dict[str, Any]:
    """两轮放在一起看：共同题的提到率、对照题、能不能下结论，和引用的网站有什么变化。只在同一个平台里比。"""
    c = compare_rounds(version, platform, cur, base, product_id=product_id, save=False)
    shared = common_rows(version, platform, product_id, [base, cur])

    def rate(g: dict[str, Any]) -> dict[str, Any]:
        return {k: g[k] for k in ("k", "n", "ci")}
    ctl = c["control"]
    return {"platform": platform, "label": platform_label(platform), "base_round": base, "cur_round": cur,
            **{k: c[k] for k in ("common_questions", "rewritten", "conclusion", "source_note")},
            "base": rate(c["base"]), "cur": rate(c["cur"]), "control": ctl and {"questions": ctl["questions"], "base": rate(ctl["base"]), "cur": rate(ctl["cur"])},
            "sources": {"kind": PLATFORMS[platform]["sources"], **source_change(shared[base], shared[cur])}}
