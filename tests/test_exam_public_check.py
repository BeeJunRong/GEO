"""公开题体检：抽样固定、对不上指纹的文件不用、只报一致和不一致。数据全是现编的，不联网。"""
from __future__ import annotations

import csv
import hashlib
import json

import pytest

from geo.llm.client import LLMError
from tools import run_public_check as tool

FIELDS = ["id", "question", "reference", "answer", "answer_segment", "evaluation_process", "label", "type"]


def _write(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, FIELDS, restval="")
        w.writeheader()
        w.writerows(rows)


def _row(n, answer="河上有一座桥。桥长 30 米。", label="正确", kind=""):
    return {"id": n, "question": "桥多长？", "reference": "河上有一座桥。\n桥长 30 米。", "answer": answer, "label": label, "type": kind}


def _judge(claim, facts, words, llm=None):
    text = claim["claim"]
    if "模型断了" in text:
        raise RuntimeError("x")
    if any(text == f["fact"] for f in facts):
        return {"verdict": "supported"}
    return {"verdict": "contradicted" if "米" in text else "unverified"}


def test_sample_is_balanced_and_repeatable(tmp_path):
    path = tmp_path / "d.csv"
    _write(path, [_row(n, label="正确" if n % 5 else "不正确") for n in range(100)])
    a, b = tool.sample(path, 20), tool.sample(path, 20)
    assert [r["id"] for r in a] == [r["id"] for r in b]
    assert sum(r["label"] == "正确" for r in a) == 10 and len({r["id"] for r in a}) == 20


def test_unknown_label_wording_is_refused(tmp_path):
    """标签写法和预期不同时，全部题会被当成「不一致」，混淆表看着正常其实是错的。"""
    path = tmp_path / "d.csv"
    _write(path, [_row(n, label="true" if n % 2 else "false") for n in range(10)])
    with pytest.raises(SystemExit) as e:
        tool.sample(path, 4)
    assert "标签" in str(e.value)


def test_table_only_has_two_answers_and_keeps_not_measured_apart(monkeypatch):
    monkeypatch.setattr(tool, "judge", _judge)
    rows = [_row(1), _row(2, "桥长 50 米。", "不正确"), _row(3, "桥是红色的。", "不正确", "幻觉"),
            _row(4, "河上有一座桥。桥是红色的。"), _row(5, "桥长 30 米。", "不正确"), _row(6, "模型断了。")]
    table, mistakes = tool.check(rows, llm=None)
    assert table == {("一致", "判为一致"): 1, ("一致", "判为不一致"): 1, ("一致", "没有测到"): 1,
                     ("不一致", "判为一致"): 1, ("不一致", "判为不一致"): 2, ("不一致", "没有测到"): 0}
    assert [(m["id"], m["unverified_only"]) for m in mistakes] == [(4, True), (5, False), (6, False)]
    assert not any("answer" in m or "reference" in m for m in mistakes)


def test_model_failure_is_not_counted_as_a_wrong_answer(monkeypatch):
    """逐项比较遇到模型超时会写「查不到」，这里要看出来是没测到。"""
    def swallow(claim, facts, words, llm=None):
        try:
            llm("", "")
        except LLMError:
            pass
        return {"verdict": "unverified"}

    def down(system, user):
        raise LLMError("超时")
    monkeypatch.setattr(tool, "judge", swallow)
    table, _ = tool.check([_row(1), _row(2, label="不正确")], llm=down)
    assert table["一致", "没有测到"] == table["不一致", "没有测到"] == 1


def test_wrong_file_is_refused(tmp_path):
    path = tmp_path / "d.csv"
    path.write_bytes(b"<html>404</html>")
    with pytest.raises(SystemExit) as e:
        tool.fetch(path)
    assert "指纹" in str(e.value)


def test_existing_good_file_is_not_downloaded_again(tmp_path, monkeypatch):
    path = tmp_path / "d.csv"
    path.write_bytes(b"ok")
    monkeypatch.setattr(tool, "SHA256", hashlib.sha256(b"ok").hexdigest())
    monkeypatch.setattr(tool.httpx, "stream", lambda *a, **k: pytest.fail("不该再下载"))
    tool.fetch(path)


def test_data_lives_in_an_ignored_folder():
    ignored = (tool.ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert str(tool.FOLDER.relative_to(tool.ROOT)).replace("\\", "/").startswith("artifacts/raw/")
    assert "artifacts/raw/" in ignored


def test_main_prints_table_and_saves_mistake_ids(tmp_path, monkeypatch, capsys):
    path = tmp_path / "synthetic_dataset.csv"
    _write(path, [_row(1), _row(2, "桥长 50 米。", "不正确", "数字错误"), _row(3, "桥是红色的。"), _row(4, "桥长 30 米。", "不正确")])
    monkeypatch.setattr(tool, "FOLDER", tmp_path)
    monkeypatch.setattr(tool, "SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(tool, "judge", _judge)
    assert tool.main(["--llm", "off", "-n", "4"]) == 0
    out = capsys.readouterr().out
    assert "不和自己的评测集合在一起" in out and "一致" in out
    saved = json.loads((tmp_path / "mistakes.json").read_text(encoding="utf-8"))
    assert {m["id"] for m in saved} == {"3", "4"}
