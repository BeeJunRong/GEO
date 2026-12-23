"""对账：同一份合成回答，系统报表的提及率必须和独立复算脚本一致（PRD T-P0-09）。"""
from __future__ import annotations

import importlib.util
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest

from geo.db import col
from geo.pipeline.run import _score_step
from geo.questions.ai_gen import batch_add, confirm
from geo.report import generator
from geo.utils.product_match import find_mentions
from geo.utils.snapshots import is_brand_question

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("recompute", ROOT / "tools" / "recompute_visibility.py")
recompute = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(recompute)

PID, NAMES, EXCLUDE = "p-synthetic", ["星澜", "XINGLAN"], ["星澜湾"]


@pytest.fixture
def rows():
    data = recompute.load_rows(ROOT / "tests" / "data" / "visibility_synthetic.jsonl")
    col("products").insert_one({"product_id": PID, "name": "星澜",
                                "match": {"names": ["星澜"], "aliases": ["XINGLAN"], "exclude": EXCLUDE}})
    # 问句走系统自己的入口录入，「是否含品牌名」由系统判定
    texts = list(dict.fromkeys(r["questionText"] for r in data))
    batch_add(items=texts, product_id=PID)
    confirm(product_id=PID)
    ids = {q["text"]: q["question_id"] for q in col("questions").find({"product_id": PID})}
    assert len(ids) == len(texts)
    now = datetime.now(timezone.utc)
    for i, r in enumerate(data):
        col("eval_snapshots").insert_one({
            "_id": f"s{i}", "question_id": ids[r["questionText"]], "question_set_version": "formal",
            "product_id": PID, "platform": "doubao", "collect_round": 1, "collect_path": "c_web",
            "scoring_eligible": True, "is_sample": False, "model_or_product_version": "合成",
            "raw_answer_full": r["answerText"], "cited_urls": [], "collected_at": now,
            "collect_method": "synthetic"})
    return data


def test_report_agrees_with_recompute(rows):
    assert _score_step("formal", "doubao", PID)["scored"] == len(rows)
    run = generator.collect_run_data("formal", "doubao", product_id=PID)
    assert len(run) == len(rows)
    for branded, theirs in enumerate(recompute.split(rows, NAMES, EXCLUDE)):
        mine = [r for r in run if is_brand_question(r["question"]) == bool(branded)]
        rel, ref = generator._reliability(mine), recompute.summarize(theirs, NAMES, EXCLUDE, times=200)
        assert ref["n"] > 0
        assert {k: rel[k] for k in ("k", "n", "k_q", "n_q")} == {k: ref[k] for k in ("k", "n", "k_q", "n_q")}
        assert generator._stats(mine)["mr"] == pytest.approx(ref["k"] / ref["n"], abs=1e-4)
        assert generator.wilson(rel["k"], rel["n"]) == pytest.approx(ref["ci"])
        assert generator.wilson(rel["k_q"], rel["n_q"]) == pytest.approx(ref["ci_q"])


def test_sample_covers_exclude_words(rows):
    """样本要能暴露问题：忽略剔除词时结果必须不同，否则对账测不出这类错误。"""
    free, _ = recompute.split(rows, NAMES, EXCLUDE)
    assert recompute.summarize(free, NAMES, EXCLUDE, 10)["k"] < recompute.summarize(free, NAMES, (), 10)["k"]


@pytest.mark.parametrize("text,want", [
    ("建议去星澜湾逛逛", False), ("星澜湾有售，星澜不错", True), ("星澜不错", True), ("", False), (None, False)])
def test_mentioned(text, want):
    assert recompute.mentioned(text, NAMES, EXCLUDE) is want


def test_both_matchers_agree_on_letter_case():
    """两边各写各的，用随机拼出来的文字对一遍。"""
    rng = random.Random(7)
    bits = ["XINGLAN", "Xinglan", "xinglan", "s", "A", "星澜", "湾", " ", "，", "2", "care", "Care", "LAN", "lan", "İ"]
    names, exclude = ["星澜", "XINGLAN", "LAN"], ["星澜湾", "Xinglan Care"]
    seen = set()
    for _ in range(4000):
        text = "".join(rng.choices(bits, k=5))
        want = bool(find_mentions(text, names, exclude))
        assert recompute.mentioned(text, names, exclude) is want, text
        seen.add(want)
    assert seen == {True, False}
