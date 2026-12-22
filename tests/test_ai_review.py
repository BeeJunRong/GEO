"""AI 审事实、AI 标注的导出和导入。用假模型和虚构资料，不连真模型。"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from geo.db import col
from geo.evalset.ai_labeler import extract_facts, review_facts
from geo.evalset.store import LabelError, load_set, save_ai_labels
from geo.facts.ai_review import apply_review, save_extracted, to_review
from geo.facts.store import add_fact, keep_fact
from geo.facts.versions import create_version
from geo.ingest.store import import_document

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import gold_ai  # noqa: E402

PID, WHO = "p-xl", {"username": "rev"}
OK = {"reason": "", "grounded": True, "specific": True, "clear_subject": True}


@pytest.fixture
def facts() -> list[str]:
    col("products").insert_one({"product_id": PID, "name": "星澜"})
    ids = []
    for n, text in enumerate(("星澜精华 30ml 售价 299 元", "让美更进一步", "星澜面霜 50g"), 1):
        ids.append(add_fact("星澜", text, "claim", f"doc://资料#{n}", "doc_extract", product_id=PID)["fact_id"])
        col("brand_facts").update_one({"fact_id": ids[-1]}, {"$set": {"doc_id": "d1", "locator": f"第{n}段", "confirmed": True}})
        if n < 3:
            col("doc_chunks").insert_one({"doc_id": "d1", "locator": f"第{n}段", "text": f"原文：{text}"})
    return ids


def _fact(fid: str) -> dict:
    return col("brand_facts").find_one({"fact_id": fid})


def _reviewer(**bad):
    """按编号答题的假模型；bad 里写哪几条的哪一项不通过。"""
    def chat(system, user, schema):
        nos = [int(x) for x in re.findall(r"^(\d+)\. ", user.split("要审的事实：")[1], re.M)]
        return {"results": [{"no": n, **OK, **{k: n not in v for k, v in bad.items()}} for n in nos]}
    return chat


def test_both_models_must_pass_every_check():
    keep = lambda **bad: [r["keep"] for r in review_facts("星澜", ["a", "b"], "原文", {"甲": _reviewer(), "乙": _reviewer(**bad)})]  # noqa: E731
    assert keep() == [True, True]
    for item in ("grounded", "specific", "clear_subject"):
        assert keep(**{item: [2]}) == [True, False]
    silent = {"甲": _reviewer(), "乙": lambda *_: {"results": []}}
    assert review_facts("星澜", ["a"], "原文", silent)[0]["keep"] is False  # 漏答不算通过


def test_extracted_facts_must_be_in_the_text():
    text = "星澜精华每瓶 30ml，\n售价 299 元。"

    def model(*facts):
        def chat(system, user, schema):
            if "facts" in schema["properties"]:
                return {"facts": [{"fact": f, "quote": q, "fact_type": "spec"} for f, q in facts]}
            return _reviewer()(system, user, schema)
        return chat

    out = extract_facts({"entity": "星澜", "text": text}, {
        "甲": model(("星澜精华每瓶 30ml", "星澜精华每瓶 30ml"), ("星澜精华每瓶 50ml", "星澜精华每瓶 30ml"), ("星澜获过奖", "获过奖")),
        "乙": model(("星澜精华一瓶 30ml", "每瓶30ml"), ("星澜精华售价 299 元", "售价299元"))})
    assert [f["fact"] for f in out] == ["星澜精华每瓶 30ml", "星澜精华售价 299 元"]  # 编数字、编引文的不要，重复的只留一条
    assert all(f["quote"] in text and f["keep"] for f in out)


def test_save_extracted(facts):
    col("doc_chunks").insert_one({"product_id": PID, "chunk_id": "c1", "doc_id": "d1", "locator": "page1", "text": "x"})
    row = lambda t, keep: {"fact": t, "fact_type": "spec", "quote": "x", "keep": keep, "each": {}}  # noqa: E731
    rows = [{"chunk_id": "c1", "facts": [row("星澜眼霜 15g", True), row("星澜喷雾 100ml", False), row("星澜眼霜 15g", True)]}]
    assert save_extracted(PID, rows, ["甲", "乙"]) == {"kept": 1, "to_human": 1}
    got = {f["fact"]: f for f in col("brand_facts").find({"input_mode": "ai_extract"})}
    assert got["星澜眼霜 15g"]["confirmed"] is True and got["星澜眼霜 15g"]["reviewed"]["kind"] == "ai"
    assert got["星澜喷雾 100ml"]["confirmed"] is False and "reviewed" not in got["星澜喷雾 100ml"]
    assert save_extracted(PID, rows, ["甲", "乙"]) == {"kept": 0, "to_human": 0}  # 再存一次不会重复


def test_review_only_marks_what_it_saw(facts):
    todo = to_review(PID)
    assert {t["fact_id"] for t in todo} == set(facts[:2])  # 第三条找不到原文，只能由人审
    rows = [{**t, "keep": t["fact_id"] == facts[0]} for t in todo]
    assert apply_review(PID, rows, ["甲", "乙"]) == {"kept": 1, "to_human": 1}
    good, bad, other = map(_fact, facts)
    assert (good["confirmed"], good["reviewed"]["kind"], good["reviewed"]["by"]) == (True, "ai", "甲、乙")
    assert bad["confirmed"] is False and "reviewed" not in bad
    assert other["confirmed"] is True and "reviewed" not in other


def test_review_never_overrides_people_or_newer_text(facts):
    rows = [{**t, "keep": False} for t in to_review(PID)]
    keep_fact(facts[0], WHO)
    col("brand_facts").update_one({"fact_id": facts[1]}, {"$set": {"fact": "星澜眼霜 15g"}})
    assert apply_review(PID, rows, ["甲", "乙"]) == {"kept": 0, "to_human": 0}
    assert _fact(facts[0])["reviewed"]["kind"] == "human" and _fact(facts[1])["confirmed"] is True


ANSWER = "星澜精华 30ml 售价 299 元。"


def _claim(verdict: str, fact_id: str | None) -> dict:
    return {"span": ANSWER[:-1], "start": 0, "end": len(ANSWER) - 1, "verdict": verdict, "fact_id": fact_id,
            "error_type": None, "time_sensitive": True}


def test_export_then_import(facts, tmp_path, capsys):
    version = create_version(PID, WHO)["version_id"]
    col("gold_items").insert_one({"item_id": "i1", "product_id": PID, "split": "practice", "group": "q", "question": "推荐？",
                                  "answer": ANSWER, "brand": "星澜", "facts_version": version, "opened_by": ["boss"]})
    assert gold_ai.main(["export", "--product", PID, "--dir", str(tmp_path)]) == 0
    item = json.loads((tmp_path / "items.jsonl").read_text(encoding="utf-8"))
    assert "opened_by" not in item and version in json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))
    assert "299" not in capsys.readouterr().out  # 屏幕上只有条数

    base = {"mentioned": True, "recommend": "recommend", "rank": None}
    row = {"item_id": "i1", "facts_version": version, "guideline": "g0.1", "models": ["甲", "乙"],
           "answers": {"甲": {**base, "facts": [_claim("supported", facts[0])]}, "乙": {**base, "facts": [_claim("unverified", None)]}}}
    out = tmp_path / "labels.jsonl"
    out.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    assert gold_ai.main(["import", "--product", PID, "--labels", str(out)]) == 0
    _, golds, source = load_set(PID, "practice")
    assert golds["i1"]["facts"][0]["disputed"] is True and (source["human"], source["ai"], source["models"]) == (0, 1, 2)


def test_labels_against_another_fact_version_are_refused(facts):
    col("gold_items").insert_one({"item_id": "i1", "product_id": PID, "split": "practice", "answer": ANSWER,
                                  "facts_version": create_version(PID, WHO)["version_id"]})
    answer = {"mentioned": False, "recommend": None, "rank": None, "facts": []}
    with pytest.raises(LabelError, match="换了事实库版本"):
        save_ai_labels(PID, [{"item_id": "i1", "facts_version": "fv-old", "answers": {"甲": answer}}])
    assert not col("gold_labels").count_documents({})


def test_import_keeps_whole_sentences(facts, tmp_path):
    """导入资料时按整句取候选事实，不在第 160 个字截断；要等人确认。"""
    import docx
    long = "星澜精华" + "温和补水" * 50 + "，每瓶 30ml。"
    d = docx.Document()
    d.add_paragraph(long + "让美更进一步。星澜面霜每罐 50g！")
    d.save(tmp_path / "资料.docx")
    import_document(tmp_path / "资料.docx", product_id=PID)
    got = list(col("brand_facts").find({"input_mode": "doc_extract", "source_url": {"$regex": "docx"}}))
    assert [f["fact"] for f in got] == [long, "星澜面霜每罐 50g！"] and not any(f["confirmed"] for f in got)
