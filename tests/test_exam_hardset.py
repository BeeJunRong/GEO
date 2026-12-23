"""难题文件本身有没有写错，以及拿它考现行规则、和基线比、故意改坏规则能不能拦下来。"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone

import pytest

from geo.db import COLLECTIONS, col
from geo.evalset import system
from geo.evalset.gate import check_release
from geo.facts.triples import today
from geo.llm import client as llm_client
from geo.scoring import extract, r4
from geo.scoring.lexicon import ACC_CATEGORIES
from tools import run_exam as tool

CASE_TYPES = {"同名词", "别名", "否定句", "只在比较里提到", "把别家的特点安到本品牌", "旧价格",
              "数字相同但说的不是一回事", "名单很长"}
ERROR_TYPES = {"factual", "outdated", "confusion", "overclaim", "bad_comparison", "fabricated"}

ITEMS, GOLDS, FACTS = tool.load_hard()
BY_ID = {i["item_id"]: i for i in ITEMS}
VERSIONS = json.loads(tool.HARD_FACTS.read_text(encoding="utf-8"))
CLAIMS = [(BY_ID[k], f) for k, g in GOLDS.items() for f in g["facts"]]


def test_enough_items_of_every_kind():
    assert len(ITEMS) == len(BY_ID) >= 60
    kinds = Counter(i["case_type"] for i in ITEMS)
    assert set(kinds) == CASE_TYPES and min(kinds.values()) >= 5
    assert {(i["case_type"], i["split"]) for i in ITEMS} == {(c, s) for c in CASE_TYPES for s in ("practice", "sealed")}
    assert abs(Counter(i["split"] for i in ITEMS)["practice"] - len(ITEMS) / 2) <= 5
    assert len({i["brand"] for i in ITEMS}) >= 4
    assert all(i["checks"] and i["source"] == "hard" and i["channel"] == "synthetic" for i in ITEMS)


def test_enough_contradictions_in_the_main_score():
    con = [i["item_id"] for i, f in CLAIMS if f["verdict"] == "contradicted" and not f["time_sensitive"]]
    assert len(set(con)) >= 25
    assert {f["verdict"] for _, f in CLAIMS} == {"supported", "contradicted", "unverified"}
    assert {f["error_type"] for _, f in CLAIMS} == ERROR_TYPES | {None}


def test_same_question_stays_in_one_split():
    groups = {}
    for i in ITEMS:
        groups.setdefault(i["question"], set()).add((i["group"], i["split"]))
    assert all(len(v) == 1 for v in groups.values())
    assert len({g for v in groups.values() for g, _ in v}) == len(groups)


def test_claims_point_to_real_text_and_real_facts():
    for item, f in CLAIMS:
        assert item["answer"][f["start"]:f["end"]] == f["span"], (item["item_id"], f["span"])
        ids = {x["fact_id"] for x in FACTS[item["facts_version"]]}
        assert (f["fact_id"] in ids) if f["verdict"] != "unverified" else f["fact_id"] is None, (item["item_id"], f["span"])
        assert (f["error_type"] is None) == (f["verdict"] != "contradicted")
        assert f["category"] in ACC_CATEGORIES and f["claim"]


def test_claims_in_one_answer_do_not_overlap():
    for g in GOLDS.values():
        spans = sorted((f["start"], f["end"]) for f in g["facts"])
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))


def test_prices_are_marked_time_sensitive():
    assert all(f["time_sensitive"] == (f["category"] == "价格区间") for _, f in CLAIMS)


def test_rank_agrees_with_the_listed_brands():
    for item in ITEMS:
        gold, brands = GOLDS[item["item_id"]], item["brands_in_order"]
        assert gold["mentioned"] == (item["brand"] in brands), item["item_id"]
        assert gold["rank"] == (brands.index(item["brand"]) + 1 if gold["mentioned"] and len(brands) > 1 else None)
        others = [item["answer"].index(b) for b in brands if b != item["brand"]]
        assert others == sorted(others)
        if not gold["mentioned"]:
            assert gold["recommend"] is None and gold["facts"] == []


def test_fact_versions_are_unchanged():
    """事实改了就要换版本号，不然以前的成绩对不上当时的事实。"""
    for v in VERSIONS:
        raw = json.dumps(v["facts"], ensure_ascii=False, sort_keys=True)
        assert v["count"] == len(v["facts"]) and v["sha256"] == hashlib.sha256(raw.encode()).hexdigest()
        lists = [f for f in v["facts"] if "products" in f]
        assert lists and all(p in f["fact"] for f in lists for p in f["products"])
    assert {f["product_list_complete"] for v in VERSIONS for f in v["facts"] if "products" in f} == {True, False}


# ---- 不用模型的考试 ----

@pytest.fixture(params=[None, 2027, 2030], ids=["今天", "2027年", "2030年"])
def any_year(request, monkeypatch):
    """题目写着「2026 年价格」。哪一年来考，成绩都要一样，不然过了年 CI 会无故变红。"""
    if not request.param:
        return

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(request.param, 1, 1, 12, tzinfo=tz)

    for name, module in list(sys.modules.items()):
        if name.startswith("geo.") and getattr(module, "datetime", None) is datetime:
            monkeypatch.setattr(module, "datetime", Later)
    assert today().year == request.param


@pytest.fixture(scope="module")
def baseline():
    return json.loads(tool.HARD_BASELINE.read_text(encoding="utf-8"))


def _exam():
    return tool.exam("hard", ITEMS, GOLDS, FACTS, llm=False, label_source={"ai": len(ITEMS), "human": 0})


@pytest.mark.usefixtures("any_year")
def test_baseline_covers_every_item_and_is_honest(baseline):
    run = _exam()
    assert baseline["items_sha256"] == run["items_sha256"], "题目或答案改过，要用 --write-baseline 重新存基线"
    assert set(baseline["status"]) == set(BY_ID)
    counts = {p: Counter(s.get(p) for s in baseline["status"].values()) for p in baseline["summary"]}
    for p, want in baseline["summary"].items():
        assert {k: counts[p][k] for k in ("right", "wrong", "unavailable")} == want
    # 没用模型时，位次和抽取测不了，基线里不能写成答对
    assert baseline["summary"]["rank"]["right"] == baseline["summary"]["fact_extract"]["right"] == 0
    assert "不是" in baseline["note"]


@pytest.mark.usefixtures("any_year")
def test_current_rules_are_no_worse_than_baseline(baseline):
    assert check_release(_exam(), baseline).reasons == []


def _always(verdict):
    return lambda claim, facts, words: system._fact(claim["span"], claim["start"], {"verdict": verdict})


@pytest.mark.usefixtures("any_year")
def test_a_broken_fact_rule_is_caught(baseline, monkeypatch):
    """故意让事实比对永远说「支持」：上线检查要拦下来，并指出是哪几题。"""
    monkeypatch.setattr(system, "judge", _always("supported"))
    r = check_release(_exam(), baseline)
    assert not r.ok and any("事实判定" in x for x in r.reasons)


@pytest.mark.usefixtures("any_year")
def test_breaking_one_right_claim_in_an_already_wrong_item_is_caught(baseline, monkeypatch):
    """多数题本来就有判错的说法。只把其中一条判对的改错，整题还是「错」，也要拦下来。"""
    item_id, claims = next((i, s["claims"]) for i, s in baseline["status"].items()
                           if s.get("fact_verdict") == "wrong" and "1" in s["claims"])
    target = GOLDS[item_id]["facts"][claims.index("1")]["claim"]
    real = system.judge
    monkeypatch.setattr(system, "judge", lambda c, *a: {**real(c, *a), "verdict": "坏了"} if c["claim"] == target else real(c, *a))
    r = check_release(_exam(), baseline)
    assert not r.ok and all(item_id in x for x in r.reasons)


@pytest.mark.usefixtures("any_year")
def test_a_broken_mention_rule_is_caught(baseline, monkeypatch):
    """故意改坏打分程序里的提及判定：不看剔除词。"""
    real = r4.find_mentions
    monkeypatch.setattr(r4, "find_mentions", lambda text, words, exclude=None: real(text, words))
    r = check_release(_exam(), baseline)
    assert not r.ok and any("提及" in x for x in r.reasons)


# ---- 用模型的考试（假模型，照着标准答案说） ----

def test_a_perfect_model_gets_full_marks_where_rules_do_not_interfere(monkeypatch):
    """抽取、位次、推荐都交给模型。模型全说对时还拿不到满分，就说明是题目、换算或计分写错了。"""
    def perfect(system_prompt, user, **kw):
        answer = user.split("回答原文：\n", 1)[1]
        item = next(i for i in ITEMS if i["answer"] == answer)
        gold = GOLDS[item["item_id"]]
        if "分档器" in system_prompt:
            return {"category": {"mentioned_only": "neutral"}.get(gold["recommend"], gold["recommend"]), "basis": ""}
        name = re.search("|".join([item["brand"], *item["brand_match"]["aliases"]]), answer, re.I).group()
        brands = [name if b == item["brand"] else b for b in item["brands_in_order"]]
        return {"brands": brands, "facts": [{k: f[k] for k in ("category", "claim", "span")} for f in gold["facts"]]}
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://stub:1/v1", "m", "k"))
    for module in (llm_client, extract):
        monkeypatch.setattr(module, "complete_json", perfect, raising=False)
    run = tool.exam("hard", ITEMS, GOLDS, FACTS, llm=True, label_source={"ai": len(ITEMS), "human": 0})
    seen = {i for i, s in run["status"].items() if s["mention"] == "right"}  # 没认出品牌的题走不到模型
    assert len(seen) >= 50 and run["errors"] == 0
    for point in ("recommend", "rank", "fact_extract"):
        assert {i for i in seen if run["status"][i][point] not in ("right", None)} == set(), point


# ---- 命令 ----

def _cli(*args):
    return tool.main([str(a) for a in args])


@pytest.mark.usefixtures("any_year")
def test_cli_passes_against_repo_baseline_without_a_database(monkeypatch, capsys):
    monkeypatch.setattr("geo.db.get_db", lambda: pytest.fail("CI 上没有数据库"))
    assert _cli("--set", "hard", "--llm", "off", "--baseline", tool.HARD_BASELINE) == 0
    out = capsys.readouterr().out
    assert "提及" in out and "没有测到" in out and "上线检查：通过" in out
    assert "没有人核对" in out and "没有记录一致率" in out


def test_cli_exits_1_when_worse_and_0_with_reason(tmp_path, monkeypatch, capsys):
    base = tmp_path / "base.json"
    assert _cli("--set", "hard", "--llm", "off", "--write-baseline", base) == 0
    monkeypatch.setattr(system, "judge", _always("unverified"))
    assert _cli("--set", "hard", "--llm", "off", "--baseline", base) == 1
    assert "不许上线" in capsys.readouterr().out
    assert _cli("--set", "hard", "--llm", "off", "--baseline", base, "--override", "只是演示") == 0
    assert "只是演示" in capsys.readouterr().out


@pytest.mark.parametrize("switch", ["on", "off"])
def test_a_baseline_written_with_the_model_passes_against_itself(tmp_path, monkeypatch, capsys, switch):
    monkeypatch.setattr(tool, "llm_conf", lambda: ("http://127.0.0.1:1/v1", "m", "k"))
    monkeypatch.setattr(tool, "answer_item", lambda item, facts: GOLDS[item["item_id"]])
    monkeypatch.setenv("GEO_CLAIM_LLM", switch)
    base = tmp_path / "base.json"
    assert _cli("--set", "hard", "--write-baseline", base) == 0
    assert _cli("--set", "hard", "--baseline", base) == 0
    monkeypatch.setenv("GEO_CLAIM_LLM", {"on": "off", "off": "on"}[switch])  # 真的换了开关，还是不能比
    assert _cli("--set", "hard", "--baseline", base) == 1
    assert "GEO_CLAIM_LLM" in capsys.readouterr().out


def test_cli_save_compares_with_the_last_release(monkeypatch, capsys):
    assert _cli("--set", "hard", "--llm", "off", "--save") == 0
    monkeypatch.setattr(system, "judge", _always("unverified"))
    assert _cli("--set", "hard", "--llm", "off", "--save") == 1
    assert _cli("--set", "hard", "--llm", "off", "--save") == 1  # 没放行的成绩不能当下一次的比较对象
    runs = list(col("gold_runs").find())
    assert [r["gate"]["ok"] for r in runs] == [True, False, False]
    assert runs[0]["product_id"] is None and runs[0]["label_source"] == {"human": 0, "ai": len(ITEMS)}
    assert all(col(c).count_documents({}) == 0 for c in COLLECTIONS if c != "gold_runs")


def test_exams_with_different_extraction_modes_are_not_compared(monkeypatch):
    """三步抽取和一次抽取的成绩差别来自做法本身，不能当成「比上次好了或差了」。"""
    monkeypatch.setattr(tool, "llm_conf", lambda: ("http://stub:1/v1", "m", "k"))
    monkeypatch.setattr(tool, "answer_item", lambda item, facts: {
        "mentioned": False, "recommend": None, "rank": None, "facts": []})
    seen = []
    monkeypatch.setattr(tool, "check_release", lambda run, previous, why: seen.append(previous) or tool.GateResult(True))
    for mode in ("single", "steps", "single"):
        monkeypatch.setenv("GEO_CLAIM_MODE", mode)
        assert _cli("--set", "hard", "--save") == 0
    runs = list(col("gold_runs").find())
    assert [r["claim_mode"] for r in runs] == ["single", "steps", "single"]
    assert seen[:2] == [None, None] and seen[2]["run_id"] == runs[0]["run_id"]


def test_a_change_of_model_is_said_out_loud(monkeypatch, capsys):
    """换了模型，对错会来回变，照样拦；但要让人看出不一定是规则变差了。"""
    monkeypatch.setattr(tool, "answer_item", lambda item, facts: {
        "mentioned": False, "recommend": None, "rank": None, "facts": []})
    for model, told in (("m1", False), ("m1", False), ("m2", True)):
        monkeypatch.setattr(tool, "llm_conf", lambda model=model: ("http://127.0.0.1:1/v1", model, "k"))
        _cli("--set", "hard", "--save")
        assert ("上次用的模型是 m1" in capsys.readouterr().out) is told


def test_an_exam_that_ended_early_is_not_the_one_to_compare_with(monkeypatch):
    """模型断开时写理由放行的那次，大多数题没有考。拿它当底，以后变差多少都看不出来。"""
    monkeypatch.setattr(tool, "llm_conf", lambda: ("http://127.0.0.1:1/v1", "m", "k"))
    service = ["好", "断开", "好"]

    def answer(item, facts):
        if service[0] == "断开":
            llm_client._count_failure(slow=False)
        return {"mentioned": False, "recommend": None, "rank": None, "facts": []}
    monkeypatch.setattr(tool, "answer_item", answer)
    seen = []
    monkeypatch.setattr(tool, "check_release", lambda run, previous, why: seen.append(previous) or tool.GateResult(True))
    while service:
        assert _cli("--set", "hard", "--save") == 0
        service.pop(0)
    runs = list(col("gold_runs").find())
    assert [bool(r["skipped"]) for r in runs] == [False, True, False]
    assert seen[2]["run_id"] == runs[0]["run_id"]


def test_exam_records_whether_claims_go_to_the_model(monkeypatch):
    monkeypatch.setattr(tool, "answer_item", lambda item, facts: {
        "mentioned": False, "recommend": None, "rank": None, "facts": []})
    seen = []
    monkeypatch.setattr(tool, "check_release", lambda run, previous, why: seen.append(previous) or tool.GateResult(True))
    for base in ("http://127.0.0.1:1/v1", "https://llm.example.com/v1", "http://127.0.0.1:1/v1"):
        monkeypatch.setattr(tool, "llm_conf", lambda base=base: (base, "m", "k"))
        assert _cli("--set", "hard", "--save") == 0
    monkeypatch.setattr(tool, "llm_conf", lambda: ("", "", ""))
    assert _cli("--set", "hard", "--llm", "off", "--save") == 0
    runs = list(col("gold_runs").find())
    assert [r["claim_llm"] for r in runs] == ["on", "off", "on", None]
    assert seen[1] is None and seen[2]["run_id"] == runs[0]["run_id"]


def test_cli_passes_the_number_of_workers(monkeypatch):
    seen = []
    real = tool.run_exam
    monkeypatch.setattr(tool, "run_exam", lambda *a, workers=1: seen.append(workers) or real(*a, workers=workers))
    assert _cli("--set", "hard", "--llm", "off") == 0
    assert _cli("--set", "hard", "--llm", "off", "--workers", "3") == 0
    assert seen == [1, 3]
    with pytest.raises(SystemExit):
        _cli("--set", "hard", "--llm", "off", "--workers", "0")


def test_cli_needs_a_model_address_unless_llm_off():
    with pytest.raises(SystemExit) as e:
        _cli("--set", "hard")
    assert "LLM_BASE_URL" in str(e.value)


# ---- 数据库里的练习份和封存份 ----

SECRET = "这是只有封存份才有的回答，檬栗挺好"
NOTHING = {"mentioned": False, "recommend": None, "rank": None, "facts": []}


@pytest.fixture
def real_set(monkeypatch):
    """读题和定答案由评测集那一块负责（evalset.store.load_set），这里用同样的返回格式顶替。"""
    items = [{"item_id": f"real-{n}", "product_id": "p-1", "source": "real", "split": "sealed", "group": f"g{n}",
              "case_type": None, "question": "哪个面霜好", "answer": SECRET, "engine": "x", "channel": "desktop",
              "date": "未知", "model": "未知", "brand": "檬栗", "brand_match": {"names": ["檬栗"]},
              "facts_version": "fv-9"} for n in range(5)]
    gold = NOTHING  # 故意全错，看会不会漏出来
    col("fact_versions").insert_one({"version_id": "fv-9", "product_id": "p-1", "facts": []})
    monkeypatch.setattr(tool, "load_set", lambda pid, split: (items, {i["item_id"]: gold for i in items}, SOURCE))
    return items


POINT = {"n": 20, "agree": 19, "rate": 0.95, "kappa": None}
AI = [{"type": "ai", "name": "模型甲"}, {"type": "ai", "name": "模型乙"}]
SOURCE = {"human": 0, "ai": 5, "half": 0, "people": 0, "models": 2,
          "agreement": [{"kind": "between", "a": AI[0], "b": AI[1], "n": 20, **dict.fromkeys(tool.POINTS, POINT)}]}


def _by_people(monkeypatch, *agreement, **source):
    """同一份题，换成人标的。"""
    items, golds, _ = tool.load_set("p-1", "practice")
    source = {"human": 5, "ai": 0, "half": 0, "people": 1, "models": 0, "agreement": list(agreement), **source}
    monkeypatch.setattr(tool, "load_set", lambda pid, split: (items, golds, source))


def _repeat(agree):
    me = {"type": "human", "name": "甲"}
    return {"kind": "repeat", "a": me, "b": me, "n": 20, **dict.fromkeys(tool.POINTS, POINT),
            "recommend": {"n": 20, "agree": agree, "rate": agree / 20, "kappa": None}}


@pytest.mark.parametrize("set_name", ["sealed", "practice"])
def test_unsteady_labels_stop_the_exam_until_a_reason_is_given(real_set, monkeypatch, set_name):
    run = ("--set", set_name, "--product", "p-1", "--llm", "off", "--save")
    _by_people(monkeypatch, _repeat(15))
    real = tool.run_exam
    monkeypatch.setattr(tool, "run_exam", lambda *a, **k: pytest.fail("还没写理由就开始考了"))
    for reason in ((), ("--override", "  ")):
        with pytest.raises(SystemExit) as e:
            _cli(*run, *reason)
        assert all(x in str(e.value) for x in ("甲", "推荐", "15/20", "--override"))
    assert col("gold_runs").count_documents({}) == 0

    monkeypatch.setattr(tool, "run_exam", real)
    assert _cli(*run, "--override", "只看个大概") == 0
    gate = col("gold_runs").find_one()["gate"]
    assert gate["ok"] and "15/20" in gate["reasons"][0] and "只看个大概" in gate["reasons"][-1]


def test_the_report_says_who_labelled_and_how_consistent(real_set, monkeypatch, capsys):
    run = ("--set", "sealed", "--product", "p-1", "--llm", "off", "--save")
    assert _cli(*run) == 0
    out = capsys.readouterr().out
    assert "2 个模型" in out and "模型甲 和 模型乙" in out and "推荐 95%（19/20）" in out
    _by_people(monkeypatch, _repeat(16), people=2, ai=2, half=1, models=1)
    assert _cli(*run) == 0
    out = capsys.readouterr().out
    assert "2 个人" in out and "1 个模型" in out and "甲 前后两次" in out and "推荐 80%（16/20）" in out
    assert "有 1 条的提及、推荐、位次是人标的" in out
    assert "AI 标注还没有做过一致性检查" in out  # 只有一个模型标过，没得比
    _by_people(monkeypatch)
    assert _cli(*run) == 0
    assert "人工标注还没有做过一致性检查" in capsys.readouterr().out
    assert [r["label_source"]["people"] for r in col("gold_runs").find()] == [0, 2, 1]


def test_sealed_prints_and_stores_totals_only(real_set, capsys):
    assert _cli("--set", "sealed", "--product", "p-1", "--llm", "off", "--save") == 0
    out = capsys.readouterr().out
    saved = json.dumps(col("gold_runs").find_one(), ensure_ascii=False, default=str)
    for text in (out, saved):
        assert SECRET not in text and "real-" not in text and "哪个面霜好" not in text
    assert "多报 5 条" in out
    run = col("gold_runs").find_one()
    assert run["product_id"] == "p-1" and run["points"]["mention"]["n"] == 5 and "status" not in run


def test_sealed_compares_within_the_same_product(real_set):
    good = {"set": "sealed", "llm": "off", "at": datetime(2026, 1, 1, tzinfo=timezone.utc), "gate": {"ok": True},
            "n_items": 5, "items_sha256": "x", "points": {}}
    col("gold_runs").insert_one({**good, "product_id": "p-other"})
    assert _cli("--set", "sealed", "--product", "p-1", "--llm", "off") == 0  # 别的产品的成绩不算上一次


def test_changed_sealed_set_can_be_compared_again_after_the_documented_steps(real_set, capsys):
    """封存份换了题：先用线上版本重考并写明原因，之后的版本就和这次比。"""
    run = ("--set", "sealed", "--product", "p-1", "--llm", "off", "--save")
    assert _cli(*run) == 0
    real_set.pop()
    assert _cli(*run) == 1
    assert "--override" in capsys.readouterr().out  # 提示里要写清楚怎么走下去
    assert _cli(*run, "--override", "封存份换题，重考线上版本") == 0
    assert _cli(*run) == 0


def test_item_without_claims_yet_is_only_asked_the_first_three(real_set, monkeypatch):
    """事实还没固定版本、人只标了前三项的题：照样能考，说法那两项不计。"""
    items, golds, source = tool.load_set("p-1", "sealed")
    half = {"mentioned": True, "recommend": "recommend", "rank": None, "facts": None}
    monkeypatch.setattr(tool, "load_set", lambda pid, split: (items, dict.fromkeys(golds, half), source))
    assert _cli("--set", "sealed", "--product", "p-1", "--llm", "off", "--save") == 0
    points = col("gold_runs").find_one()["points"]
    assert points["mention"]["k"] == 5 and points["fact_verdict"]["n"] == points["fact_extract"]["n"] == 0


def test_only_hard_items_can_be_written_as_a_baseline(real_set, tmp_path):
    for name in ("sealed", "practice"):
        with pytest.raises(SystemExit) as e:
            _cli("--set", name, "--product", "p-1", "--llm", "off", "--write-baseline", tmp_path / "b.json")
        assert e.value.code == 2
    assert not list(tmp_path.iterdir())


def test_deleted_fact_version_is_not_used(real_set):
    col("fact_versions").update_one({}, {"$set": {"deleted_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}})
    with pytest.raises(KeyError):
        _cli("--set", "sealed", "--product", "p-1", "--llm", "off")


def test_no_labelled_items_is_reported_not_scored(monkeypatch, capsys):
    monkeypatch.setattr(tool, "load_set", lambda pid, split: ([], {}, {**SOURCE, "ai": 0, "models": 0, "agreement": []}))
    assert _cli("--set", "practice", "--product", "p-1", "--llm", "off") == 1
    out = capsys.readouterr().out
    assert "没有" in out and "0.0%" not in out


def test_the_report_says_when_the_exam_ended_early(capsys):
    tool.show({**_exam(), "skipped": 7}, None)
    assert "还有 7 题没有考" in capsys.readouterr().out


def test_product_is_required_for_real_sets():
    with pytest.raises(SystemExit):
        _cli("--set", "sealed", "--llm", "off")


def test_deployed_version_is_recorded(monkeypatch):
    """部署后的镜像里没有 git，成绩上要写发版时的版本，不然不知道是哪一版考的。"""
    monkeypatch.setattr(tool.get_settings(), "version", "abc1234-1222")
    assert tool._code_version() == "abc1234-1222"


@pytest.mark.parametrize("set_name", ["sealed", "practice"])
def test_real_answers_say_where_to_look_for_contradictions(real_set, capsys, set_name):
    _cli("--set", set_name, "--product", "p-1", "--llm", "off")
    assert "真实回答里矛盾很少，矛盾判得准不准主要看难题" in capsys.readouterr().out
    _cli("--set", "hard", "--llm", "off")
    assert "真实回答里矛盾很少" not in capsys.readouterr().out


def test_practice_mistakes_are_counted_by_point_and_verdict(monkeypatch, capsys):
    """真实回答没有题型。错题按考点数，多的在前；事实判定再写明把什么判成了什么。"""
    text = "檬栗含甲，含乙，含丙，售价 9 元"
    def fact(n, verdict, **kw):
        return {"span": text[n * 3:n * 3 + 3], "start": n * 3, "end": n * 3 + 3, "verdict": verdict, "error_type": None,
                "fact_id": None, "time_sensitive": False, **kw}
    def answer(rank, *verdicts, **kw):
        return {"mentioned": True, "recommend": "recommend", "rank": rank, "facts": [fact(n, v, **kw) for n, v in enumerate(verdicts) if v]}
    con, sup, un = "contradicted", "supported", "unverified"
    rows = {  # 题号: (标准答案, 系统答案)
        "a": (answer(1, con, con, sup), answer(1, un, un, sup)),
        "b": (answer(1, con, sup), answer(1, un, None)),       # 第二条系统没抽到
        "c": (answer(1, sup), answer(1, sup)),
        "d": (answer(1, sup), answer(2, con)),
        "e": (answer(1, sup, time_sensitive=True), answer(1, un)),
        "f": ({**answer(1, con), "facts": [fact(0, con, disputed=True)]}, answer(3, sup)),  # 说不拢的不算错
        "g": (answer(1, sup), {**answer(1), "facts": "unavailable"}),  # 没测到不是答错
    }
    items = [{"item_id": k, "product_id": "p-1", "source": "real", "split": "practice", "group": k, "case_type": None,
              "question": "问", "answer": text, "brand": "檬栗", "facts_version": None} for k in rows]
    monkeypatch.setattr(tool, "load_set", lambda pid, split: (items, {k: v[0] for k, v in rows.items()}, SOURCE))
    monkeypatch.setattr(tool, "rule_only", lambda claims: lambda item, facts: rows[item["item_id"]][1])
    _cli("--set", "practice", "--product", "p-1", "--llm", "off")
    out = capsys.readouterr().out
    assert "未分类" not in out
    assert out[out.index("答错的题："):].split("\n\n")[0].splitlines() == [
        "答错的题：",
        "  事实判定 3 题：a，b，d",
        "    矛盾→查不到 3 条：a，b",
        "    支持→没抽到 1 条：b",
        "    支持→矛盾 1 条：d",
        "  位次 2 题：d，f",
        "  事实抽取 1 题：b",
        "  会过期的说法 1 题：e"]
