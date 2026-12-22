"""AI 标注：两个模型各标一遍再合成；用假模型测合成规则，不连真模型。"""
from geo.evalset import ai_labeler as al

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
    assert out["merged"]["rank"] == 1 and out["disputed"] == []


def test_single_brand_has_no_rank():
    assert run(fake(brands=("星云坊",)), fake(brands=("星云坊",)))["merged"]["rank"] is None


def test_agreement_is_kept():
    out = run(fake(claims=["含 5% 烟酰胺"]), fake(claims=["精华含 5% 烟酰胺"]))
    (f,) = out["merged"]["facts"]
    assert (f["verdict"], f["fact_id"]) == ("supported", "f1") and ANSWER[f["start"]:f["end"]] == f["span"]


def test_verdict_disagreement_becomes_unverified_and_is_flagged():
    out = run(fake(claims=["含 5% 烟酰胺"]), fake(claims=["含 5% 烟酰胺"], verdict="contradicted", error_type="factual"))
    (f,) = out["merged"]["facts"]
    assert f["verdict"] == "unverified" and f["fact_id"] is None and f["error_type"] is None
    assert [d.split(":")[0] for d in out["disputed"]] == ["verdict"]


def test_claim_rejected_by_one_model_is_dropped_and_flagged():
    out = run(fake(claims=["售价 199 元"]), fake(keep=False))
    assert out["merged"]["facts"] == [] and out["disputed"][0].startswith("claim:")


def test_verdict_without_a_real_fact_is_not_trusted():
    out = run(fake(claims=["售价 199 元"], fact_id="f9", verdict="contradicted"),
              fake(claims=["售价 199 元"], fact_id="", verdict="contradicted"))
    assert out["merged"]["facts"][0]["verdict"] == "unverified"


def test_missing_reply_counts_as_unverified():
    out = run(fake(claims=["含 5% 烟酰胺", "售价 199 元"], skip=(2,)), fake(claims=["含 5% 烟酰胺", "售价 199 元"]))
    assert len(out["merged"]["facts"]) == 1  # 第 2 条漏答，不能当成同意


def test_disagreement_on_mention_is_flagged_not_guessed():
    out = run(fake(), fake(hit=False))
    assert "mentioned" in out["disputed"]


def test_reply_format_is_checked():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from ai_label import fits, sample
    schema = al._obj(category={"type": "string", "enum": ["a", "b"]}, rows={"type": "array", "items": al._obj(no=al._INT)})
    assert sample(schema) == {"category": "a|b", "rows": [{"no": 1}]}
    assert fits({"category": "a", "rows": [{"no": 2}]}, schema)
    for bad in ({"category": "c", "rows": []}, {"category": "a"}, {"category": "a", "rows": [{"no": "2"}]}, []):
        assert not fits(bad, schema)
