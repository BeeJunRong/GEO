"""AI 标注：两个模型各标一遍再合成；用假模型测合成规则，不连真模型。"""
import sys
from pathlib import Path

import pytest

from geo.evalset import ai_labeler as al
from geo.evalset.store import check_answer

ANSWER = "**星云坊**的精华含 5% 烟酰胺，30ml 售价 199 元。\n禾木里也可以考虑。"
ITEM = {"item_id": "t1", "brand": "星云坊", "brand_match": {"names": ["星云坊"], "aliases": ["NEBULA"], "exclude": ["星云坊路"]},
        "question": "精华推荐？", "answer": ANSWER}
FACTS = [{"fact_id": "f1", "entity": "星云坊", "fact": "精华含 5% 烟酰胺"}]


def fake(brands=("星云坊", "禾木里"), hit=True, name="星云坊", category="recommend", claims=(), keep=True,
         verdict="supported", fact_id="f1", error_type="", skip=()):
    def chat(system, user, schema):
        keys = schema["properties"]
        if "target_mentioned" in keys:
            return {"brands": list(brands), "target_mentioned": hit, "target_name": name}
        if "category" in keys:
            return {"evidence": "x", "category": category}
        if "claims" in keys:
            return {"claims": [{"span": c} for c in claims]}
        nos = [int(x) for x in __import__("re").findall(r"^(\d+)\. 片段", user, __import__("re").M) if int(x) not in skip]
        if "is_claim" in keys["results"]["items"]["properties"]:
            return {"results": [{"no": n, "is_claim": keep} for n in nos]}
        return {"results": [{"no": n, "reason": "", "fact_id": fact_id, "verdict": verdict,
                             "error_type": error_type, "time_sensitive": False} for n in nos]}
    return chat


def run(a, b):
    return al.label_item(ITEM, FACTS, {"a": a, "b": b})


def test_locate_ignores_markdown_and_spaces():
    s, e = al.locate(ANSWER, "星云坊的精华含5%烟酰胺")
    assert ANSWER[s:e] == "星云坊**的精华含 5% 烟酰胺"
    assert al.locate(ANSWER, "没有这句话") is None and al.locate(ANSWER, " ") is None


def test_rank_follows_answer_order_not_model_order():
    out = run(fake(brands=("禾木里", "星云坊", "编出来的牌子")), fake())
    assert out["a"]["rank"] == out["b"]["rank"] == 1


def test_single_brand_has_no_rank():
    assert run(fake(brands=("星云坊",)), fake())["a"]["rank"] is None


def test_both_judge_the_same_list_of_claims():
    """两边找到的说法合在一起，各自逐条判断。"""
    out = run(fake(claims=["含 5% 烟酰胺"]), fake(claims=["精华含 5% 烟酰胺", "售价 199 元"]))
    assert [f["span"] for f in out["a"]["facts"]] == [f["span"] for f in out["b"]["facts"]] == ["含 5% 烟酰胺", "售价 199 元"]
    assert all(ANSWER[f["start"]:f["end"]] == f["span"] for f in out["a"]["facts"])


def test_each_model_keeps_its_own_verdict():
    one = ["含 5% 烟酰胺"]
    out = run(fake(claims=one), fake(claims=one, verdict="contradicted", error_type="outdated"))
    assert [out[k]["facts"][0]["verdict"] for k in "ab"] == ["supported", "contradicted"]
    assert out["b"]["facts"][0]["error_type"] == "outdated"
    assert run(fake(claims=one), fake(keep=False))["b"]["facts"] == []


def test_verdict_without_a_real_fact_is_not_trusted():
    for fid in ("f9", ""):
        out = run(fake(claims=["售价 199 元"], fact_id=fid, verdict="contradicted"), fake())
        assert (out["a"]["facts"][0]["verdict"], out["a"]["facts"][0]["fact_id"]) == ("unverified", None)


def test_fact_id_copied_with_brackets_still_counts():
    out = run(fake(claims=["含 5% 烟酰胺"], fact_id="[f1]"), fake())
    assert (out["a"]["facts"][0]["verdict"], out["a"]["facts"][0]["fact_id"]) == ("supported", "f1")


def test_missing_reply_is_not_a_yes():
    both = ["含 5% 烟酰胺", "售价 199 元"]
    out = run(fake(claims=both, skip=(2,)), fake(claims=both))
    assert (len(out["a"]["facts"]), len(out["b"]["facts"])) == (1, 2)


def test_answers_can_be_saved_as_labels():
    """标出来的能通过人工标注同样的检查，矛盾没写清类型时也不会存不进去。"""
    out = run(fake(claims=["售价 199 元"], verdict="contradicted", error_type="不知道"), fake(hit=False))
    assert check_answer(out["a"], ANSWER, {"f1"})["facts"][0]["error_type"] == "factual"
    assert check_answer(out["b"], ANSWER, {"f1"}) == {"mentioned": False, "recommend": None, "rank": None, "facts": []}


@pytest.mark.parametrize("parallel", [1, 4])
def test_run_takes_turns_and_isolates_errors(tmp_path, monkeypatch, parallel):
    """每趟只用一个模型；一条出错不影响别的；重跑时不用再问。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import ai_label
    asked = []

    def ask(self, system, user, schema):
        asked.append(self.model)
        if user == "bad":
            raise RuntimeError
        return {"x": user}

    monkeypatch.setattr(ai_label.Cached, "_ask", ask)

    def go():
        chats = {m: ai_label.Cached("", m, tmp_path / f"{m}.jsonl", 1) for m in "ab"}
        return ai_label.run([{"id": str(i)} for i in range(9)] + [{"id": "bad"}], "id",
                            lambda r: {m: c("", r["id"], {}) for m, c in chats.items()}, chats, parallel)

    done, errors = go()
    assert len(done) == 9 and errors == {"bad": "RuntimeError"} and done["3"] == {"a": {"x": "3"}, "b": {"x": "3"}}
    first_b = asked.index("b")
    assert asked[:first_b].count("a") == 10  # a 问完全部，才换成 b
    asked.clear()
    assert len(go()[0]) == 9 and set(asked) == {"a"}


def test_reply_format_is_checked():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from ai_label import fits, sample
    schema = al._obj(category={"type": "string", "enum": ["a", "b"]}, rows={"type": "array", "items": al._obj(no=al._INT)})
    assert sample(schema) == {"category": "a|b", "rows": [{"no": 1}]}
    assert fits({"category": "a", "rows": [{"no": 2}]}, schema)
    for bad in ({"category": "c", "rows": []}, {"category": "a"}, {"category": "a", "rows": [{"no": "2"}]}, []):
        assert not fits(bad, schema)
