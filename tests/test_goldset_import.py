"""评测集导入：抽样、分两份、只留约定字段。回答全部虚构。"""
from __future__ import annotations

import importlib.util
import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from geo.db import col
from geo.evalset.importer import import_answers, read_rows
from geo.evalset.store import save_items
from geo.utils.product_match import ProductNotFound

PID = "p-xl"
ENGINES = ("引擎一", "引擎二", "引擎三", "引擎四", "引擎五")
K1 = {"item_id", "source", "split", "group", "case_type", "question", "answer", "engine", "channel",
      "date", "model", "brand", "brand_match", "product_id", "facts_version"}

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("import_gold", ROOT / "tools" / "import_gold.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


@pytest.fixture(autouse=True)
def product():
    col("products").insert_one({"product_id": PID, "name": "星澜",
                                "match": {"names": ["星澜"], "aliases": ["XINGLAN"], "exclude": ["星澜湾"]}})


def _rows(yes: int = 24, no: int = 20) -> list[dict]:
    """每个引擎 yes 条提到、no 条没提到；提到的只来自 19 个问题，和真实情况一样。"""
    out = []
    for e in ENGINES:
        for i in range(yes):
            out.append({"question": f"保湿精华推荐哪个？第{i % 19}问", "answer": f"{e}第{i}条：可以看看星澜。",
                        "engine": e, "channel": "official_api", "date": "2026-11-02", "model": "m-1",
                        "mentioned": True, "vendorId": "V-778", "judge": "供应商说推荐"})
        for i in range(no):
            out.append({"question": f"护手霜怎么选？第{i}问", "answer": f"{e}第{i}条：看成分。", "engine": e,
                        "channel": "desktop", "date": None, "mentioned": False, "vendorId": "V-779"})
    return out


def _hit(item: dict) -> bool:
    return "星澜" in item["answer"]


def test_quota_per_engine_and_mentioned():
    items = import_answers(_rows(), PID, seed=1)
    assert len(items) == 100 and len({i["item_id"] for i in items}) == 100
    assert Counter(i["engine"] for i in items) == {e: 20 for e in ENGINES}
    assert sum(map(_hit, items)) == 70


def test_only_agreed_fields_are_kept():
    items = import_answers(_rows(), PID, seed=1)
    assert all(set(i) == K1 for i in items)
    text = json.dumps(items, ensure_ascii=False)
    assert "V-77" not in text and "供应商" not in text
    one = next(i for i in items if not _hit(i))
    assert (one["date"], one["model"], one["source"], one["facts_version"]) == ("未知", "未知", "real", None)
    assert one["brand"] == "星澜" and one["brand_match"] == {"names": ["星澜"], "aliases": ["XINGLAN"], "exclude": ["星澜湾"]}


def test_same_question_never_in_both_halves():
    for seed in range(20):
        items = import_answers(_rows(), PID, seed=seed)
        where = defaultdict(set)
        for i in items:
            where[i["question"]].add(i["split"])
        assert all(len(s) == 1 for s in where.values())
        size = Counter(i["split"] for i in items)
        assert set(size) == {"practice", "sealed"} and abs(size["practice"] - size["sealed"]) <= 10
        hits = Counter(i["split"] for i in items if _hit(i))
        assert abs(hits["practice"] - hits["sealed"]) <= 10


def test_small_wording_differences_are_one_question():
    rows = _rows()
    for n, r in enumerate(rows):  # 全角半角、空格、标点不同，仍是同一个问题
        if n % 2:
            r["question"] = " " + r["question"].replace("？", " ?")
    items = import_answers(rows, PID, seed=3)
    where = defaultdict(set)
    for i in items:
        where[i["question"].replace(" ", "").replace("?", "？")].add((i["group"], i["split"]))
    assert all(len(s) == 1 for s in where.values())


def test_same_seed_same_result_whatever_the_file_order():
    rows = _rows()
    a, b = import_answers(rows, PID, seed=5), import_answers(rows[::-1], PID, seed=5)
    assert {i["item_id"]: i["split"] for i in a} == {i["item_id"]: i["split"] for i in b}
    assert {i["item_id"] for i in import_answers(rows, PID, seed=6)} != {i["item_id"] for i in a}


def test_engine_with_few_mentions_is_made_up_by_others():
    rows = [r for r in _rows() if not (r["engine"] == "引擎一" and r["mentioned"]
                                       and int(r["answer"].split("第")[1].split("条")[0]) >= 6)]
    items = import_answers(rows, PID, seed=1)
    hits = Counter(i["engine"] for i in items if _hit(i))
    assert hits["引擎一"] == 6 and sum(hits.values()) == 70
    assert Counter(i["engine"] for i in items) == {e: 20 for e in ENGINES}


def test_not_enough_answers_is_an_error_not_a_smaller_set():
    with pytest.raises(ValueError, match="引擎"):
        import_answers(_rows(yes=5, no=5), PID, seed=1)
    with pytest.raises(ValueError, match="70"):
        import_answers(_rows(yes=8, no=20), PID, seed=1)


def test_repeated_and_empty_answers_are_dropped():
    rows = _rows(yes=20, no=20)
    items = import_answers(rows + rows + [{**rows[0], "answer": "  "}, {**rows[0], "question": ""}], PID, seed=1)
    assert len({(i["engine"], i["question"], i["answer"]) for i in items}) == 100


def test_unknown_channel_is_rejected():
    rows = _rows()
    rows[0]["channel"] = "网页版"
    with pytest.raises(ValueError, match="网页版"):
        import_answers(rows, PID, seed=1)


def test_unknown_product():
    with pytest.raises(ProductNotFound):
        import_answers(_rows(), "p-none", seed=1)


def test_second_batch_follows_the_earlier_split():
    first = import_answers(_rows(), PID, seed=1)
    assert save_items(first) == 100
    assert save_items(first) == 0  # 重复导入不会多出题
    # 看过详情的问题已转到练习份，新补的同一个问题不能再进封存份
    opened = next(i for i in first if i["split"] == "sealed" and _hit(i))
    col("gold_items").update_many({"group": opened["group"]}, {"$set": {"split": "practice"}})
    split = {i["group"]: i["split"] for i in col("gold_items").find()}
    more = _rows()
    for r in more:
        r["answer"] += "补充。"
    second = import_answers(more, PID, seed=2)
    assert all(i["split"] == split[i["group"]] for i in second if i["group"] in split)
    assert {i["split"] for i in second if i["group"] == opened["group"]} <= {"practice"}


def test_new_questions_go_to_the_smaller_half_first():
    """封存份被看掉以后补题：先补少的那份，不能还是各补一半。"""
    save_items(import_answers(_rows(), PID, seed=1))
    col("gold_items").update_many({}, {"$set": {"split": "practice"}})
    more = [{**r, "question": "又" + r["question"]} for r in _rows()]
    second = import_answers(more, PID, per_engine=6, mentioned=20, seed=2)
    assert {i["split"] for i in second} == {"sealed"}
    save_items(second)
    where = defaultdict(set)
    for i in [*col("gold_items").find(), *import_answers(_rows(yes=30) + more, PID, seed=3)]:
        where[i["group"]].add(i["split"])
    assert all(len(s) == 1 for s in where.values())  # 新旧问题混着补，同一个问题也只在一份里


# ---- 命令行工具 ----

def _write(path: Path, rows: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n\n", encoding="utf-8")
    return path


def _vendor_rows() -> list[dict]:
    return [{"q": r["question"], "text": r["answer"], "src": r["engine"], "when": r["date"], "hit": "是" if r["mentioned"] else "否",
             "kind": "API" if r["channel"] == "official_api" else "客户端", "vendorId": "V-1"} for r in _rows()]


MAPPING = {"question": "q", "answer": "text", "engine": "src", "channel": "kind", "date": "when", "mentioned": "hit",
           "values": {"channel": {"API": "official_api", "客户端": "desktop"}}}


def test_mapping_is_configurable(tmp_path):
    rows = read_rows(_write(tmp_path / "a.jsonl", _vendor_rows()), MAPPING)
    assert set(rows[0]) == {"question", "answer", "engine", "channel", "date", "model", "mentioned"}
    assert rows[0]["channel"] == "official_api" and rows[0]["mentioned"] is True and rows[-1]["mentioned"] is False


def test_tool_imports_and_prints_only_counts(tmp_path, capsys):
    data = _write(tmp_path / "a.jsonl", _vendor_rows())
    conf = tmp_path / "map.json"
    conf.write_text(json.dumps(MAPPING, ensure_ascii=False), encoding="utf-8")
    args = [str(data), "--product", PID, "--map", str(conf), "--seed", "7"]
    assert tool.main([*args, "--dry-run"]) == 0
    assert col("gold_items").count_documents({}) == 0
    assert tool.main(args) == 0
    assert col("gold_items").count_documents({}) == 100
    assert all(set(d) - {"_id"} == K1 for d in col("gold_items").find())
    out = capsys.readouterr().out
    assert "100" in out and "可以看看星澜" not in out and "护手霜" not in out  # 不把回答打到屏幕和日志里
    assert col("audit_logs").count_documents({"action": "goldset_imported", "target": PID}) == 1


@pytest.mark.parametrize("bad,word", [("{坏的", "第 2 行"), ('{"q": "问"}', "第 2 行")])
def test_tool_reports_bad_lines(tmp_path, bad, word, capsys):
    data = tmp_path / "a.jsonl"
    data.write_text(json.dumps(_vendor_rows()[0], ensure_ascii=False) + "\n" + bad + "\n", encoding="utf-8")
    conf = tmp_path / "map.json"
    conf.write_text(json.dumps(MAPPING, ensure_ascii=False), encoding="utf-8")
    assert tool.main([str(data), "--product", PID, "--map", str(conf), "--seed", "7"]) == 1
    assert word in capsys.readouterr().err


@pytest.mark.parametrize("written,day", [
    ("2026-12-05", "2026-12-05"), ("2026/12/05", "2026-12-05"), ("2026年12月5日", "2026-12-05"), ("2026-12-5", "2026-12-05"),
    ("2026.12.5", "2026-12-05"), (" 2026/1/9 8:30 ", "2026-01-09"), ("2026-12-05 23:30:00", "2026-12-05"),
    ("2026-12-05T20:00:00Z", "2026-12-06"), ("2026-12-31 20:00:00+00:00", "2027-01-01"),  # 写明了时区的，换成北京时间
    ("2026/12/5 8:30:00Z", "2026-12-05"),
    (None, "未知"), ("", "未知"), ("未知", "未知")])
def test_dates_in_common_formats_are_understood(tmp_path, written, day):
    rows = _vendor_rows()[:1]
    rows[0]["when"] = written
    assert read_rows(_write(tmp_path / "a.jsonl", rows), MAPPING)[0]["date"] == day


@pytest.mark.parametrize("written", ["上周五", "12月5日", "2026-13-40", "2026-12", "05/12/2026", "2026-12-05 至 2026-12-08", 1765000000])
def test_unreadable_date_is_an_error_not_unknown(tmp_path, written):
    """当成没有日期的话，考试会悄悄改用事实版本的日期来判新旧。"""
    rows = _vendor_rows()[:2]
    rows[1]["when"] = written
    with pytest.raises(ValueError, match=f"第 2 行.*{written}"):
        read_rows(_write(tmp_path / "a.jsonl", rows), MAPPING)


def test_unclear_mention_flag_is_an_error(tmp_path):
    rows = _vendor_rows()
    rows[0]["hit"] = "可能"
    with pytest.raises(ValueError, match="第 1 行"):
        read_rows(_write(tmp_path / "a.jsonl", rows), MAPPING)
