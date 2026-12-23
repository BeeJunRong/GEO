"""混合检索：关键词和向量一起搜，按名次合并，再重排。模型不可用时退回现在的做法。本文件只用假模型。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from geo.db import col
from geo.rag import embed, hybrid, qa
from geo.rag.hybrid import fuse, search
from geo.rag.index import retrieve

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ["甲精华售价 299 元", "乙面霜适合干性皮肤", "门店在城东路", "甲精华容量 30ml"]


def _encode(near: dict[str, list[float]]):
    """假向量模型：按表返回向量，表里没有的和谁都不像。"""
    return lambda texts: np.array([near.get(t, [0.0, 1.0]) for t in texts])


def _same_order(query, texts):
    return [-float(i) for i in range(len(texts))]


def test_fuse_adds_reciprocal_ranks():
    """两路都排得靠前的，胜过只在一路排第一的。"""
    out = fuse([[0, 1, 2], [3, 1, 0]])
    assert [i for _, i in out][:2] == [0, 1] and set(i for _, i in out) == {0, 1, 2, 3}
    assert out[0][0] == pytest.approx(1 / 61 + 1 / 63)


def test_vector_side_finds_what_keywords_miss():
    q = "脸上起皮用什么"
    enc = _encode({q: [1.0, 0.0], TEXTS[1]: [0.9, 0.1]})
    assert [i for _, i in search(q, TEXTS, 5, encode=enc, rerank=_same_order)] == [1]


def test_keyword_side_finds_what_vectors_miss():
    q = "甲精华容量 30ml"
    got = [i for _, i in search(q, TEXTS, 5, encode=_encode({q: [1.0, 0.0]}), rerank=_same_order)]
    assert got[0] == 3


def test_reranker_has_the_last_word():
    q = "甲精华"
    seen = []

    def rerank(query, texts):
        seen.append((query, list(texts)))
        return [1.0 if "容量" in t else 0.0 for t in texts]
    got = search(q, TEXTS, 1, encode=_encode({q: [1.0, 0.0]}), rerank=rerank)
    assert got == [(1.0, 3)]
    assert seen[0][0] == q and set(seen[0][1]) == {TEXTS[0], TEXTS[3]}  # 不相关的不送去重排


def test_nothing_relevant_returns_nothing():
    """两路都没过门槛就是查不到，不能硬凑几条。"""
    def rerank(*_):
        pytest.fail("没有候选，不该调用重排模型")
    assert search("quantum", TEXTS, 5, encode=_encode({"quantum": [1.0, 0.0]}), rerank=rerank) == []
    assert search("甲", [], 5, encode=_encode({}), rerank=rerank) == []


# ---- 接到两个调用处 ----
P = {"product_id": "p-h"}


def _facts():
    for i, t in enumerate(TEXTS):
        col("brand_facts").insert_one({"fact_id": f"f{i}", "entity": "甲", "fact": t, **P})


def _fake_models(monkeypatch, q, near, rerank=_same_order):
    monkeypatch.setattr(embed, "encode", _encode({q: [1.0, 0.0], **near}))
    monkeypatch.setattr(embed, "rerank", rerank)


def test_default_is_vectors_then_keywords(monkeypatch):
    """换个说法也要找得到，写内容和问答用同一种排法；向量没命中或用不了，再用关键词。"""
    monkeypatch.delenv("GEO_RETRIEVAL", raising=False)
    _facts()

    def boom(*_):
        pytest.fail("没有开启混合检索，不该加载重排模型")
    q = "脸上起皮用什么"
    _fake_models(monkeypatch, q, {TEXTS[1]: [0.9, 0.1], "甲 " + TEXTS[1]: [0.9, 0.1]}, boom)
    assert [f["fact_id"] for f in retrieve(q, product_id="p-h")] == ["f1"]
    assert [t for _, t, _ in qa.recall(q, product_id="p-h")[0]] == [TEXTS[1]]
    _fake_models(monkeypatch, "容量 30ml", {}, boom)
    assert [f["fact_id"] for f in retrieve("容量 30ml", 1, product_id="p-h")] == ["f3"]

    def broken(_):
        raise OSError("没有模型")
    monkeypatch.setattr(embed, "encode", broken)
    assert [f["fact_id"] for f in retrieve("容量 30ml", 1, product_id="p-h")] == ["f3"]


def test_on_for_facts_and_qa(monkeypatch):
    monkeypatch.setenv("GEO_RETRIEVAL", "hybrid")
    _facts()
    q = "脸上起皮用什么"
    _fake_models(monkeypatch, q, {TEXTS[1]: [0.9, 0.1], "甲 " + TEXTS[1]: [0.9, 0.1]})
    assert [f["fact_id"] for f in retrieve(q, product_id="p-h")] == ["f1"]
    hits, sources, _ = qa.recall(q, product_id="p-h")
    assert [t for _, t, _ in hits] == [TEXTS[1]] and sources[0]["locator"] == "f1"


@pytest.mark.parametrize("broken", ["encode", "rerank"])
def test_model_failure_falls_back(monkeypatch, broken):
    """向量或重排任一个用不了，整次查询退回现在的做法，结果和没开启时一样。"""
    _facts()
    q = "甲精华容量 30ml"
    monkeypatch.delenv("GEO_RETRIEVAL", raising=False)

    def boom(*_):
        raise OSError("模型下载失败")
    _fake_models(monkeypatch, q, {})
    if broken == "encode":
        monkeypatch.setattr(embed, "encode", boom)
    before = [f["fact_id"] for f in retrieve(q, product_id="p-h")], qa.recall(q, product_id="p-h")
    monkeypatch.setenv("GEO_RETRIEVAL", "hybrid")
    monkeypatch.setattr(embed, broken, boom)
    assert ([f["fact_id"] for f in retrieve(q, product_id="p-h")], qa.recall(q, product_id="p-h")) == before


def test_other_products_stay_out(monkeypatch):
    monkeypatch.setenv("GEO_RETRIEVAL", "hybrid")
    _facts()
    col("brand_facts").insert_one({"fact_id": "other", "entity": "丙", "fact": "甲精华容量 30ml", "product_id": "p-other"})
    q = "甲精华容量 30ml"
    _fake_models(monkeypatch, q, {})
    assert "other" not in [f["fact_id"] for f in retrieve(q, 10, product_id="p-h")]


# ---- 评测脚本 ----
def test_eval_data_is_complete():
    d = json.loads((ROOT / "tests/data/retrieval_eval.json").read_text(encoding="utf-8"))
    ids = [f["id"] for f in d["facts"]]
    assert len(d["questions"]) == 30 and len(set(ids)) == len(ids) >= 40
    assert all(q["answer"] in ids for q in d["questions"])
    assert len({q["q"] for q in d["questions"]}) == 30


def _eval_mod(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    import eval_retrieval
    return eval_retrieval


@pytest.mark.parametrize("base,new,better", [
    ([(20, 25, 28), (22, 26, 28)], (25, 27, 29), True),
    ([(20, 25, 28), (22, 26, 28)], (22, 26, 28), False),   # 一样，不算提高
    ([(20, 25, 28), (22, 26, 28)], (25, 27, 27), False),   # 有一项变差
    ([(20, 25, 28), (22, 26, 28)], (21, 27, 29), False),   # 比不过现在最好的那种
])
def test_eval_verdict(monkeypatch, base, new, better):
    assert _eval_mod(monkeypatch).improved(base, new) is better


def test_eval_without_models_says_not_measured():
    """模型装不上时，只报关键词的数，其他写没有测到，不能拿退回后的结果冒充。"""
    code = ("import sys, runpy; sys.modules['sentence_transformers'] = None; "
            f"sys.argv = ['x']; runpy.run_path(r'{ROOT / 'tools' / 'eval_retrieval.py'}', run_name='__main__')")
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    assert r.returncode == 1, r.stdout + r.stderr
    assert "没有测到" in r.stdout and "不能设为默认" in r.stdout and "关键词" in r.stdout


# ---- 问答不重复 ----
@pytest.mark.parametrize("chunk,fact,shown", [
    ("甲精华容量 30ml，开封后 6 个月内用完。", "甲精华容量 30ml，开封后 6 个月内用完。", ["甲精华容量 30ml，开封后 6 个月内用完。"]),
    ("甲精华容量 30ml，开封后 6 个月内用完。", "甲精华容量 30ml", ["甲精华容量 30ml，开封后 6 个月内用完。"]),  # 事实只是其中半句
    ("甲精华容量 30ml", "甲精华 容量30ml。", ["甲精华容量 30ml"]),  # 只差空格和句号
    ("甲精华容量 30ml", "甲精华容量 50ml", ["甲精华容量 30ml", "甲精华容量 50ml"])])  # 数字不同就是两句话
def test_the_same_sentence_is_answered_once(monkeypatch, chunk, fact, shown):
    monkeypatch.setattr(qa, "rank", lambda q, texts, k: [(9.0 - i, i) for i in range(len(texts))][:k])
    col("documents").insert_one({"doc_id": "d1", "filename": "说明.docx", "product_id": "p-h"})
    col("doc_chunks").insert_one({"doc_id": "d1", "locator": "para1", "text": chunk, "product_id": "p-h"})
    col("brand_facts").insert_one({"fact_id": "f1", "entity": "甲", "fact": fact, "confirmed": True, "product_id": "p-h"})
    a = qa.answer_question("甲精华容量多少 ml", product_id="p-h")
    assert sorted(a["answer"].split("\n\n")) == sorted(shown) and len(a["sources"]) == len(shown)


def test_a_dropped_repeat_makes_room_for_the_next(monkeypatch):
    monkeypatch.setattr(qa, "rank", lambda q, texts, k: [(9.0 - i, i) for i in range(len(texts))][:k])
    col("doc_chunks").insert_many([{"doc_id": "d1", "locator": f"para{i}", "text": t, "product_id": "p-h"}
                                   for i, t in enumerate(["甲精华容量 30ml", "甲精华容量30ml。", "甲精华售价 299 元"])])
    assert [t for _, t, _ in qa.recall("甲精华", 2, product_id="p-h")[0]] == ["甲精华容量 30ml", "甲精华售价 299 元"]
