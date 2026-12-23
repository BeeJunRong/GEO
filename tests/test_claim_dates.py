"""有效期：按回答采集那天判。旧值不能判「支持」；有新值时判「矛盾、过时」，没有新值时查不到。数据全部虚构。"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import test_claim_wording as wording

from geo.collector.platforms import WEB
from geo.facts import triples
from geo.scoring import claims
from geo.scoring.claims import judge_claim, parse_triples, to_day
from geo.scoring.r4 import score_snapshot

SUP, CON, UNK = "supported", "contradicted", "unverified"
PRICE, LINE, INGR, SALE, EFFECT = "价格区间", "主营产品线", "成分", "渠道", "功效宣称"
BRAND = ["甲", "JIA"]
MAY, JULY = date(2026, 5, 10), date(2026, 7, 10)


def T(value, unit="元", subject="甲精华", attribute="价格", polarity="+", valid_from=None, valid_to=None, **kw):
    return {"subject": subject, "attribute": attribute, "value": value, "unit": unit, "polarity": polarity,
            "valid_from": valid_from, "valid_to": valid_to, **kw}


def fact(fid, text, *rows, **kw):
    return {"fact_id": fid, "entity": "甲", "fact": text, "triples": list(rows), **kw}


OLD = fact("f-old", "甲精华售价 299 元", T("299", valid_to="2026-05-31"))
NEW = fact("f-new", "甲精华售价 259 元", T("259", valid_from="2026-06-01"))


def judge(claim, category, facts, day, llm=None):
    v = judge_claim(claim, category, facts, BRAND, llm=llm, day=day)
    return v.verdict, v.error_type, v.fact_id


# ---- 按回答采集那天判 ----

def test_same_claim_is_right_then_and_wrong_later():
    assert judge("甲精华售价 299 元", PRICE, [OLD, NEW], MAY) == (SUP, None, "f-old")
    assert judge("甲精华售价 299 元", PRICE, [OLD, NEW], JULY) == (CON, "outdated", "f-new")
    assert judge("甲精华售价 259 元", PRICE, [OLD, NEW], JULY) == (SUP, None, "f-new")
    assert judge("甲精华售价 999 元", PRICE, [OLD, NEW], JULY) == (CON, "factual", "f-new")


def test_old_value_without_a_new_one_is_unknown():
    for claim in ("甲精华售价 299 元", "甲精华售价 999 元"):
        assert judge(claim, PRICE, [OLD], JULY) == (UNK, None, None)


def test_last_and_first_day_count():
    assert judge("甲精华售价 299 元", PRICE, [OLD], date(2026, 5, 31))[0] == SUP
    assert judge("甲精华售价 299 元", PRICE, [OLD], date(2026, 6, 1))[0] == UNK
    assert judge("甲精华售价 259 元", PRICE, [NEW], date(2026, 6, 1))[0] == SUP


def test_value_that_has_not_started_is_neither_right_nor_wrong():
    assert judge("甲精华售价 259 元", PRICE, [NEW], MAY)[0] == UNK
    assert judge("甲精华售价 259 元", PRICE, [OLD, NEW], MAY)[0] == UNK      # 说得早了，但不能说它错
    assert judge("甲精华售价 999 元", PRICE, [OLD, NEW], MAY) == (CON, "factual", "f-old")


def test_new_value_must_be_the_same_thing():
    cream = fact("f-c", "甲面霜售价 199 元", T("199", subject="甲面霜"))
    big = fact("f-b", "甲精华 50ml 售价 459 元", T("459", scope=["50ml"]))
    small = fact("f-s", "甲精华 30ml 售价 299 元", T("299", scope=["30ml"], valid_to="2026-05-31"))
    assert judge("甲精华售价 299 元", PRICE, [OLD, cream], JULY)[0] == UNK
    assert judge("甲精华售价 299 元", PRICE, [small, big], JULY)[0] == UNK
    # 旧值和新值都写着 30ml，说法没写规格但对得上旧值，说的就是这一款
    now = fact("f-n", "甲精华 30ml 售价 259 元", T("259", scope=["30ml"]))
    assert judge("甲精华售价 299 元", PRICE, [small, big, now], JULY) == (CON, "outdated", "f-n")


def test_other_ingredients_and_shops_are_not_new_values():
    """换了一家店、多了一种成分，不等于原来的没有了；写明「不含」才算。"""
    shop = [fact("f-1", "甲在京东有售", T("京东", "", "甲", "渠道", valid_to="2026-05-31")),
            fact("f-2", "甲在天猫有售", T("天猫", "", "甲", "渠道"))]
    assert judge("甲在京东有售", SALE, shop, JULY)[0] == UNK
    formula = [fact("f-1", "甲精华含酒精", T("酒精", "", attribute="成分", valid_to="2026-05-31")),
               fact("f-2", "甲精华含烟酰胺", T("烟酰胺", "", attribute="成分"))]
    assert judge("甲精华含酒精", INGR, formula, JULY)[0] == UNK
    formula.append(fact("f-3", "甲精华不含酒精", T("酒精", "", attribute="成分", polarity="-")))
    assert judge("甲精华含酒精", INGR, formula, JULY) == (CON, "outdated", "f-3")


def test_text_and_list_of_an_expired_fact_are_not_used():
    seen = []

    def llm(system, user):
        seen.append(user)
        return {"basis": "", "verdict": UNK}
    skin = fact("f-1", "甲面霜质地清爽", T("质地清爽", "", "甲面霜", "描述", valid_to="2026-05-31"))
    assert judge("甲面霜质地厚重", EFFECT, [skin], JULY, llm)[0] == UNK and not seen
    judge("甲面霜质地厚重", EFFECT, [skin], MAY, llm)
    assert len(seen) == 1
    items = fact("f-2", "甲有精华和面霜", T("精华", "", "甲", "产品", valid_to="2026-05-31"),
                 products=["精华", "面霜"], product_list_complete=True)
    assert judge("甲推出了口红", LINE, [items], MAY)[:2] == (CON, "fabricated")
    assert judge("甲推出了口红", LINE, [items], JULY)[0] == UNK


def test_triples_waiting_for_a_second_look_are_not_used():
    f = {**fact("f-1", "甲精华售价 259 元", T("299")), "triples_stale": True}
    assert judge("甲精华售价 299 元", PRICE, [f], JULY)[0] == UNK
    assert judge("甲精华售价 999 元", PRICE, [f], JULY)[0] == UNK
    # 页面写着「没保存之前，这条事实不拿来核对」：原文和产品清单也不给
    skin = {**fact("f-2", "甲面霜质地清爽，不黏腻", T("质地清爽", "", "甲面霜", "描述"), products=["面霜"], product_list_complete=True),
            "triples_stale": True}
    asked = []

    def llm(system, user):
        asked.append(user)
        return {"basis": "甲面霜质地清爽", "verdict": SUP}
    assert judge("甲面霜质地很清爽", EFFECT, [skin], JULY, llm)[0] == UNK and not asked
    assert judge("甲推出了口红", LINE, [skin], JULY)[0] == UNK


def test_no_date_means_today():
    today = date.today()
    f = fact("f-1", "甲精华售价 299 元", T("299", valid_to=(today - timedelta(days=1)).isoformat()))
    assert judge_claim("甲精华售价 299 元", PRICE, [f], BRAND).verdict == UNK
    assert judge("甲精华售价 299 元", PRICE, [f], today - timedelta(days=1))[0] == SUP


def test_since_when_is_read_from_the_text():
    text = "甲精华从 2026 年 6 月 15 日起售价 259 元，此前售价 299 元"
    assert [(t.value, t.valid_from) for t in parse_triples(text, "甲") if t.quantity] == [("259", "2026-06-15")]
    f = [{"fact_id": "f-1", "entity": "甲", "fact": text}]
    assert judge("甲精华售价 259 元", PRICE, f, date(2026, 6, 14))[0] == UNK
    assert judge("甲精华售价 259 元", PRICE, f, date(2026, 6, 15))[0] == SUP
    assert judge("甲精华售价 299 元", PRICE, f, JULY)[:2] == (CON, "outdated")
    # 回答自己说「以后才改价」，也按回答那天看
    price = [{"fact_id": "f-1", "entity": "甲", "fact": "甲精华售价 259 元"}]
    claim = "甲精华从 2026 年 6 月起售价 299 元"
    assert (judge(claim, PRICE, price, MAY)[0], judge(claim, PRICE, price, JULY)[0]) == (UNK, CON)


# ---- 从快照取日期 ----

@pytest.mark.parametrize("at,want", [
    (datetime(2026, 5, 31, 15, 59, tzinfo=timezone.utc), date(2026, 5, 31)),
    (datetime(2026, 5, 31, 16, 0), date(2026, 6, 1)),            # 库里存的是 UTC，不带时区；北京已经是 6 月 1 日
    ("2026-05-31T16:00:00+00:00", date(2026, 6, 1)), ("2026-05-31T16:00:00Z", date(2026, 6, 1)),   # 导出的原始回答是这种写法
    ("2026-05-31", date(2026, 5, 31)), ("2026-05-31T09:00:00", date(2026, 5, 31)), ("未知", None), (None, None)])
def test_to_day(at, want):
    assert to_day(at) == want


def test_scoring_uses_the_day_the_answer_was_collected(monkeypatch):
    from geo.scoring import extract
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://x", "m", ""))
    monkeypatch.setattr(extract, "extract_from_answer", lambda *a, **k: {
        "brands": ["甲"], "facts": [{"category": PRICE, "claim": "甲精华售价 299 元", "span": "售价 299 元"}]})
    monkeypatch.setattr(extract, "ask_json", lambda *a, **k: {"category": "neutral", "basis": "甲"})

    def verdict(at):
        snap = {"_id": "s-1", "question_id": "q-1", "question_set_version": "v", "raw_answer_full": "甲精华售价 299 元",
                "collect_path": WEB, "scoring_eligible": True, "platform": "doubao", "collected_at": at,
                "model_or_product_version": "x", "collect_method": "manual", "repeat_idx": 1}
        item = score_snapshot(snap, "甲", fact_entries=[OLD, NEW])[0]["acc_items"][0]
        return item["verdict"], item["error_type"]
    assert verdict(datetime(2026, 5, 10)) == (SUP, None)
    assert verdict(datetime(2026, 7, 10)) == (CON, "outdated")


# ---- 存起来再读出来，和直接拆原文一样 ----

def _wording():
    for table in (wording.SUPPORTED, wording.CONTRADICTED, wording.NOT_CONTRADICTED):
        for line in table.strip().splitlines():
            claim, category, text = line.split("|")
            yield claim, wording.CATEGORY[category], text


def test_stored_triples_give_the_same_verdict_as_the_text():
    """存的时候丢了规格、条件，就会把对的说成错的。"""
    for claim, category, text in _wording():
        plain = {"fact_id": "f-1", "entity": "甲", "fact": text}
        stored = json.loads(json.dumps({**plain, "triples": triples.split(plain)}))
        assert judge(claim, category, [stored], None) == judge(claim, category, [plain], None), (claim, text)


def test_stored_triples_read_back_the_same():
    hard = json.loads((Path(__file__).parent / "data" / "gold_hard_facts.json").read_text(encoding="utf-8"))
    facts = [f for v in hard for f in v["facts"]]
    facts += [{"entity": "甲", "fact": t} for claim, _, text in _wording() for t in (claim, text)]
    facts += [{"entity": "JIA 甲", "fact": t} for t in (
        "JIA 甲精华约 299 元", "甲精华 299 元起", "甲精华 300 多元", "甲精华质保 2 年", "甲品牌 2013 年左右创立", "甲有 200 多家门店",
        "甲精华每 100ml 含 5g 糖", "甲果汁含糖 3.2g/100克", "甲精华全成分：水、甘油、烟酰胺、泛醇", "甲耳机续航 30 小时（开启降噪）",
        "甲付款后约 48 小时内发货", "甲精华 1 升装", "甲精华售价 199-259 元", "甲手机 5000mAh", "甲耳机充电 90 分钟，续航 1.5 天",
        "甲精华售价不到 300 元", "甲套装 2 支 399 元", "甲精华质保 18 个月", "甲门店超过 200 家", "甲精华低至 199 元", "甲 30 天无理由退货",
        "甲精华售价 1.2 万元", "甲精华售价 $30", "甲牛奶每 100ml 含蛋白质 3.2-3.6g", "甲自 2024 年 13 月起售价 9 元")]
    for f in facts:
        want = [_plain(t) for t in parse_triples(f["fact"], f["entity"])]
        got = [_plain(claims._from_stored(t)) for t in json.loads(json.dumps(triples.split(f)))]
        assert got == want, f["fact"]


def _plain(t):
    q = t.quantity
    number = q and (round(q.lo, 6), round(q.hi, 6), q.unit, q.approx, q.starts_from)
    return t.subject, t.attribute, None if q else t.value, t.polarity, number, t.scope, t.rest, t.valid_from


# ---- 复查时补的：加了有效期以后新出现的误判 ----

def test_full_line_facts_do_not_reach_other_things_through_the_old_value():
    """「全线产品」管不到别家的、旧款的、瓶盖；旧值和新值也一样管不到。"""
    whole = [fact("f-1", "甲全线产品含酒精", T("酒精", "", "甲全线产品", "成分", valid_to="2026-05-31")),
             fact("f-2", "甲全线产品不含酒精", T("酒精", "", "甲全线产品", "成分", "-", valid_from="2026-06-01"))]
    for claim in ("乙精华含酒精", "甲面霜的平替含酒精", "甲竞品精华含酒精", "甲包装瓶盖含酒精"):
        assert judge(claim, INGR, whole, JULY)[0] == UNK, claim
    assert judge("甲精华含酒精", INGR, whole, JULY) == (CON, "outdated", "f-2")


def test_discontinued_product_is_outdated_not_made_up():
    """资料里写着卖到五月的产品，不能说成「没有的事」。"""
    known = [fact("f-1", "甲推出了云朵面霜", T("云朵面霜", "", "甲", "产品", valid_to="2026-05-31")),
             fact("f-2", "甲现有精华和眼霜", products=["精华", "眼霜"], product_list_complete=True)]
    assert judge("甲推出了云朵面霜", LINE, known, JULY) == (CON, "outdated", "f-2")
    assert judge("甲推出了流星口红", LINE, known, JULY) == (CON, "fabricated", "f-2")


@pytest.mark.parametrize("period", [{"valid_to": "2026-05-31"}, {"valid_from": "2026-08-01"}])
def test_model_is_not_asked_about_a_product_sold_before_or_later(period):
    """清单只列现在卖的。规则已经知道它以前卖过或快要卖了，再让模型看清单，只会说成编造。"""
    asked = []
    known = [fact("f-1", "甲推出了云朵面霜", T("云朵面霜", "", "甲", "产品", **period)),
             fact("f-2", "甲现有 K1、K2", products=["K1", "K2"], product_list_complete=True)]
    assert judge("甲推出了云朵面霜", LINE, known, JULY, lambda s, u: asked.append(u))[0] == UNK and not asked


@pytest.mark.parametrize("other", [
    fact("f-1", "甲云朵面霜售价 99 元", T("99", subject="甲云朵面霜", valid_to="2026-05-31")),
    fact("f-1", "甲云朵面霜售价 99 元", T("99", subject="甲云朵面霜", valid_from="2026-08-01")),
    fact("f-1", "甲的老产品清单", T("老产品清单", "", "甲", "描述", valid_to="2026-05-31"), products=["甲 云朵面霜"], product_list_complete=True),
    fact("f-1", "甲推出过一款云朵系列", T("云朵面霜", "", "甲", "产品", valid_to="2026-05-31"), triples_edited=True),
    fact("f-1", "甲推出了云朵面霜", T("云朵面霜", "", "甲", "产品"), triples_stale=True)])
def test_a_product_named_in_an_unusable_fact_is_not_made_up(other):
    """过期、没生效、等人重看的资料不给模型看，但里面提到过的产品是有的，不能只拿现在的清单去问。"""
    asked = []
    known = [other, fact("f-2", "甲的产品清单", products=["K1", "K2"], product_list_complete=True)]
    assert judge("甲推出了云朵面霜", LINE, known, JULY, lambda s, u: asked.append(u))[0] == UNK and not asked
    judge("甲推出了流星口红", LINE, known, JULY, lambda s, u: asked.append(u) or {"verdict": UNK})
    assert len(asked) == 1 and "云朵" not in asked[0]


def test_old_and_new_size_named_together():
    """「有 30ml 和 50ml 两种」：50ml 对得上，30ml 可能还有存货，不判矛盾。"""
    size = [fact("f-1", "甲精华 30ml", T("30", "ml", attribute="容量", valid_to="2026-05-31")),
            fact("f-2", "甲精华 50ml", T("50", "ml", attribute="容量", valid_from="2026-06-01"))]
    for claim in ("甲精华有 30ml 和 50ml 两种", "甲精华有 30ml 及 50ml 两种规格"):
        assert judge(claim, LINE, size, JULY)[0] == UNK, claim
    assert judge("甲精华 30ml", LINE, size, JULY)[:2] == (CON, "outdated")


def test_today_is_beijing_today(monkeypatch):
    """服务器用 UTC 时，北京的早上还是「昨天」。"""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 5, 31, 17, 0, tzinfo=timezone.utc)   # 北京 6 月 1 日 1 点
    monkeypatch.setattr(claims, "datetime", Clock)
    assert judge_claim("甲精华售价 259 元", PRICE, [NEW], BRAND).verdict == SUP


def test_old_value_with_other_conditions_is_not_outdated():
    """说法比旧值多出条件或看不懂的话时，拿不准说的是不是同一件事。"""
    for claim in ("甲精华售价 299 元（学生专享）", "甲精华售价 299 元（旧包装）", "甲精华售价 299 元的说法不准", "甲精华京东售价 299 元",
                  "甲精华 50ml 售价 299 元"):
        assert judge(claim, PRICE, [OLD, NEW], JULY)[0] == UNK, claim
    shops = [fact("f-1", "甲有 100 家门店", T("100", "家", "甲", "门店数", valid_to="2026-05-31")),
             fact("f-2", "甲有 160 家门店", T("160", "家", "甲", "门店数", valid_from="2026-06-01"))]
    assert judge("甲有 100 家门店（含加盟）", "服务网点", shops, JULY)[0] == UNK
    assert judge("甲有 100 家门店", "服务网点", shops, JULY) == (CON, "outdated", "f-2")


def test_launch_year_of_a_discontinued_product_is_not_wrong():
    known = [fact("f-1", "甲推出了云朵面霜", T("云朵面霜", "", "甲", "产品", valid_to="2026-05-31")),
             fact("f-2", "甲现有精华和眼霜", products=["精华", "眼霜"], product_list_complete=True)]
    for claim in ("2025 年甲推出了云朵面霜", "甲在 2025 年推出了云朵面霜"):
        assert judge(claim, LINE, known, JULY)[0] == UNK, claim
