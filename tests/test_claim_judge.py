"""逐项比较：主体、属性、单位都对上才比。最要紧的是不误判「矛盾」，拿不准一律「查不到」。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from geo.llm.client import LLMError
from geo.scoring import extract, r4
from geo.scoring.claims import _JUDGE_SYSTEM, judge_claim, parse_triples

SUP, CON, UNK = "supported", "contradicted", "unverified"
PRICE, LINE, YEAR, SHIP, SHOP, INGR, EFFECT, SALE = (
    "价格区间", "主营产品线", "成立年份", "交期", "服务网点", "成分", "功效宣称", "渠道")
BRAND = ["甲", "JIA"]


def F(*texts, **kw):
    return [{"fact_id": f"f-{i}", "entity": "甲", "fact": t, **kw} for i, t in enumerate(texts, 1)]


def judge(claim, category, *facts, llm=None):
    return judge_claim(claim, category, F(*facts), BRAND, llm=llm)


# ---- 开发计划 4.1 必须通过的例子 ----
def test_plan_price_and_year():
    fact = "2013 年上市，价格 299 元"
    price = judge("价格 999 元，2013 年上市", PRICE, fact)
    assert (price.verdict, price.time_sensitive, price.fact_id, price.method) == (CON, True, "f-1", "rule")
    assert price.basis == fact and price.error_type == "factual"
    year = judge("价格 999 元，2013 年上市", YEAR, fact)
    assert (year.verdict, year.time_sensitive, year.error_type) == (SUP, False, None)


@pytest.mark.parametrize("claim,category,fact,want", [
    ("价格很平价", PRICE, "价格 299 元", UNK),
    ("含酒精", INGR, "不含酒精", CON),
    ("甲面霜 30ml", LINE, "甲精华 30ml", UNK),
    ("甲精华 50ml", LINE, "甲精华 30ml", CON),
    ("含 5% 烟酰胺", INGR, "容量 5ml", UNK),
])
def test_plan_examples(claim, category, fact, want):
    assert judge(claim, category, fact).verdict == want


def test_old_price_is_outdated():
    """资料写明了以前的价格，回答还在说那个价：错在过时，不是编的。"""
    fact = "甲精华售价 259 元，此前售价 299 元"
    assert [judge(f"甲精华售价 {n} 元", PRICE, fact).error_type for n in (299, 999)] == ["outdated", "factual"]


def _products(names, complete):
    return [{"fact_id": "f-list", "entity": "甲", "fact": "甲的产品清单", "products": names,
             "product_list_complete": complete}]


@pytest.mark.parametrize("complete,want,error", [(True, CON, "fabricated"), (False, UNK, None), (None, UNK, None)])
def test_plan_product_list(complete, want, error):
    v = judge_claim("甲推出了星云面霜", LINE, _products(["甲精华", "甲口红"], complete), BRAND)
    assert (v.verdict, v.error_type) == (want, error)


# ---- 数值：写法不同但说的是同一件事 ----
@pytest.mark.parametrize("claim,fact", [
    ("甲精华售价２９９元", "甲精华 售价 299 元"),
    ("甲精华的价格是 299 块", "甲精华 价格：￥299"),
    ("甲精华定价两百九十九元", "甲精华定价 299 元"),
    ("甲精华售价在 200 到 300 元", "甲精华售价 299 元"),
    ("甲精华售价约 300 元", "甲精华售价 299 元"),
    ("甲精华售价 300 元左右", "甲精华售价 299 元"),
    ("甲精华 299 元", "甲精华的官方售价为 299 元"),
    ("299 元的甲精华", "甲精华售价 299 元"),
    ("甲精华容量 30 毫升", "甲精华 30ml"),
    ("甲精华净含量为 0.03L", "甲精华 30ml"),
    ("甲精华 30ml，售价 299 元", "甲精华 30ml 299 元"),
    ("甲面霜 50 克", "甲面霜净含量 50g"),
    ("甲成立于 2013 年", "甲品牌创立于2013年"),
    ("甲成立于 2013 年", "JIA甲诞 生 于 2 0 1 3 年，后来加入某集团"),
    ("2013 年，甲品牌成立", "甲成立于二〇一三年"),
    ("该品牌成立于 2013 年", "甲成立于 2013 年"),
    ("JIA 于 2013 年创立", "甲成立于 2013 年"),
    ("甲在全国有 200 家门店", "甲全国线下门店 200 家"),
    ("甲拥有超过 200 家门店", "甲拥有 235 家门店"),
    ("甲下单后 48 小时内发货", "48 小时内发货"),
    ("甲 2 天内发货", "甲 48 小时内发货"),
    ("甲精华含 5% 烟酰胺", "甲精华添加烟酰胺，浓度 5%"),
    ("甲精华添加了 5% 的烟酰胺", "甲精华烟酰胺含量为 5%"),
])
def test_number_supported(claim, fact):
    v = judge(claim, _guess(claim), fact)
    assert (v.verdict, v.fact_id, v.method) == (SUP, "f-1", "rule"), v


def _guess(claim: str) -> str:
    for words, cat in (("成立创立诞生", YEAR), ("发货", SHIP), ("门店", SHOP), ("酰胺", INGR), ("元块价", PRICE)):
        if any(w in claim for w in ([words] if cat in (SHIP, SHOP, INGR) else
                                    [words[i:i + 2] for i in range(0, len(words), 2)] if cat == YEAR else words)):
            return cat
    return LINE


@pytest.mark.parametrize("claim,category,fact,ts", [
    ("甲精华售价 999 元", PRICE, "甲精华售价 299 元", True),
    ("甲精华售价 100 到 150 元", PRICE, "甲精华售价 299 元", True),
    ("甲精华售价约 600 元", PRICE, "甲精华售价 299 元", True),
    ("甲精华售价两千元", PRICE, "甲精华售价 299 元", True),
    ("甲精华 50ml", LINE, "甲精华 0.03 升", False),
    ("甲成立于 2015 年", YEAR, "甲成立于 2013 年", False),
    ("甲在全国有 500 家门店", SHOP, "甲全国线下门店 200 家", False),
    ("甲 24 小时内发货", SHIP, "甲 7 天内发货", False),
    ("甲精华含 10% 烟酰胺", INGR, "甲精华含 5% 烟酰胺", False),
    ("甲精华保质期 5 年", LINE, "甲精华保质期 36 个月", False),
])
def test_number_contradicted(claim, category, fact, ts):
    v = judge(claim, category, fact)
    assert (v.verdict, v.error_type, v.time_sensitive, v.fact_id) == (CON, "factual", ts, "f-1"), v


# ---- 最要紧的一组：看着不一样，但不能判矛盾 ----
@pytest.mark.parametrize("claim,category,fact", [
    # 说的不是同一个产品、同一个规格、同一件事
    ("甲面霜售价 399 元", PRICE, "甲精华售价 299 元"),
    ("甲的产品售价 399 元", PRICE, "甲精华售价 299 元"),
    ("甲精华套装售价 599 元", PRICE, "甲精华售价 299 元"),
    ("甲精华 50ml 售价 459 元", PRICE, "甲精华 30ml 售价 299 元"),
    ("甲精华 50ml，售价 459 元", PRICE, "甲精华 30ml，售价 299 元"),
    ("甲精华（50ml）售价 459 元", PRICE, "甲精华（30ml）售价 299 元"),
    ("甲精华售价 459 元/50ml", PRICE, "甲精华售价 299 元/30ml"),
    ("甲精华 459 元", PRICE, "甲精华 30ml 299 元"),
    ("甲精华两支装 499 元", PRICE, "甲精华售价 299 元"),
    ("甲精华 499 元两支", PRICE, "甲精华售价 299 元"),
    ("甲精华活动价 199 元", PRICE, "甲精华售价 299 元"),
    ("甲精华到手价 199 元", PRICE, "甲精华售价 299 元"),
    ("甲精华原价 399 元", PRICE, "甲精华售价 299 元"),
    ("甲精华立减 50 元", PRICE, "甲精华售价 299 元"),
    ("甲精华满 300 元减 50 元", PRICE, "甲精华售价 299 元"),
    ("甲精华天猫售价 269 元", PRICE, "甲精华官网售价 299 元"),
    ("甲精华天猫售价 269 元", PRICE, "甲精华售价 299 元"),
    ("甲精华 2019 年售价 199 元", PRICE, "甲精华售价 299 元"),
    ("甲精华上市时售价 199 元", PRICE, "甲精华售价 299 元"),
    ("甲精华曾卖到 599 元", PRICE, "甲精华售价 299 元"),
    ("甲精华比面霜贵 100 元", PRICE, "甲精华售价 299 元"),
    ("甲精华从 399 元降到 299 元", PRICE, "甲精华售价 299 元"),
    ("甲精华售价 300 元", PRICE, "甲精华售价 299 元"),
    ("甲精华售价 299 元起", PRICE, "甲精华售价 399 元"),
    ("甲精华售价 40 美元", PRICE, "甲精华售价 299 元"),
    ("甲精华售价几百元", PRICE, "甲精华售价 99 元"),
    ("甲精华售价百元级", PRICE, "甲精华售价 299 元"),
    ("乙精华售价 999 元", PRICE, "甲精华售价 299 元"),
    ("甲获得 5000 万元融资", PRICE, "甲售价 299 元"),
    ("甲精华小样 5ml", LINE, "甲精华 30ml"),
    ("甲精华附赠 5ml 小样", LINE, "甲精华 30ml"),
    ("甲精华有 30ml 和 50ml 两种规格", LINE, "甲精华 30ml"),
    ("甲精华 30ml×2", LINE, "甲精华 50ml"),
    ("甲精华每次用 2ml", LINE, "甲精华 30ml"),
    ("甲手机支持 5G", LINE, "甲手机重 200 克"),
    # 年份：成立、上市、推出某个产品、进入某地是不同的事
    ("甲 2015 年上市", YEAR, "甲成立于 2013 年"),
    ("甲 2018 年推出面霜", YEAR, "甲 2013 年上市"),
    ("甲 2015 年成立了研发中心", YEAR, "甲成立于 2013 年"),
    ("甲母公司成立于 2010 年", YEAR, "甲成立于 2013 年"),
    ("甲 2019 年加入某集团", YEAR, "甲成立于 2013 年"),
    ("甲已有 10 年历史", YEAR, "甲成立于 2013 年"),
    ("甲成立 10 周年", YEAR, "甲成立于 2013 年"),
    ("乙成立于 2017 年", YEAR, "甲成立于 2013 年"),
    ("甲成立于 90 年代", YEAR, "甲成立于 2013 年"),
    ("甲约 2014 年成立", YEAR, "甲成立于 2013 年"),
    ("甲 2020 年在纽交所上市", YEAR, "甲 2013 年上市"),
    # 网点、交期
    ("甲在北京有 10 家门店", SHOP, "甲在全国有 200 家门店"),
    ("甲在全国有 50 家专柜", SHOP, "甲在全国有 200 家门店"),
    ("甲覆盖 30 个城市", SHOP, "甲在全国有 200 家门店"),
    ("甲 3 天内到货", SHIP, "甲 48 小时内发货"),
    ("甲 7 天无理由退货", SHIP, "甲 48 小时内发货"),
    ("甲 2 个工作日内发货", SHIP, "甲 24 小时内发货"),
    # 成分
    ("甲面霜含酒精", INGR, "甲精华不含酒精"),
    ("甲含酒精", INGR, "甲精华不含酒精"),
    ("甲精华含鲸蜡硬脂醇", INGR, "甲精华不含酒精"),
    ("甲精华含酒精", INGR, "甲精华不含变性酒精"),
    ("甲精华是否含酒精？", INGR, "甲精华不含酒精"),
    ("甲精华可能含酒精", INGR, "甲精华不含酒精"),
    ("据说甲精华含酒精", INGR, "甲精华不含酒精"),
    ("很多人以为甲精华含酒精", INGR, "甲精华不含酒精"),
    ("甲精华并不是不含酒精", INGR, "甲精华含酒精"),
    ("甲精华含 5% 烟酰胺", INGR, "甲精华含 5% 透明质酸"),
    ("甲精华含 5g 糖", INGR, "甲精华净含量 30g"),
    # 功效和渠道
    ("甲眼线笔不仅防水", EFFECT, "甲眼线笔防水"),
    ("甲眼线笔不易脱妆", EFFECT, "甲眼线笔防水"),
    ("甲面霜防水", EFFECT, "甲眼线笔不防水"),
    ("甲不仅在京东有售", SALE, "甲在京东有售"),
    ("甲在京东的售价不高", SALE, "甲在京东有售"),
])
def test_never_contradicted(claim, category, fact):
    assert judge(claim, category, fact).verdict != CON
    if category not in (EFFECT, SALE):  # 事实和说法对调也一样
        assert judge(fact, category, claim).verdict != CON


# ---- 文字：肯定和否定相反 ----
@pytest.mark.parametrize("claim,category,fact", [
    ("甲精华含有酒精", INGR, "甲精华不含酒精"),
    ("甲精华添加了香精", INGR, "甲精华未添加香精"),
    ("甲精华含香精", INGR, "甲精华零添加香精"),
    ("甲精华含酒精", INGR, "甲精华无酒精"),
    ("甲精华含乙醇", INGR, "甲精华不含酒精"),
    ("甲精华含色素", INGR, "甲精华不含任何酒精、香精、色素"),
    ("甲精华含酒精", INGR, "甲精华 0 酒精"),
    ("甲精华含酒精", INGR, "甲精华酒精零添加"),
    ("甲精华含酒精", INGR, "甲精华既不含香精也不含酒精"),
    ("甲精华不含烟酰胺", INGR, "甲精华含 5% 烟酰胺"),
    ("甲精华完全不含烟酰胺", INGR, "甲精华含有烟酰胺和泛醇"),
    ("甲精华含酒精", INGR, "甲全线产品不含酒精"),
    ("甲精华温和，不含烟酰胺", INGR, "甲精华含烟酰胺"),
    ("甲眼线笔不防水", EFFECT, "甲眼线笔防水"),
    ("甲眼线笔防水", EFFECT, "甲眼线笔不能防水"),
    ("甲面霜具有美白功效", EFFECT, "甲面霜没有美白效果"),
    ("甲面霜适合敏感肌", EFFECT, "甲面霜不适合敏感肌"),
    ("甲没有线下门店", SHOP, "甲有线下门店"),
    ("甲有 200 家门店", SHOP, "甲没有线下门店"),
    ("甲在京东有售", SALE, "甲未入驻京东"),
    ("甲不在天猫销售", SALE, "甲在天猫销售"),
    ("可以在天猫购买甲", SALE, "甲没有入驻天猫"),
])
def test_opposite_polarity(claim, category, fact):
    v = judge(claim, category, fact)
    assert (v.verdict, v.error_type, v.method, v.basis) == (CON, "factual", "rule", fact), v


@pytest.mark.parametrize("claim,category,fact", [
    ("甲精华不含酒精", INGR, "甲精华无酒精添加"),
    ("甲精华不含香精", INGR, "甲精华不含酒精、香精和色素"),
    ("甲精华含玻尿酸", INGR, "甲精华含有透明质酸"),
    ("甲精华含烟酰胺", INGR, "甲精华含 5% 烟酰胺"),
    ("甲眼线笔可以防水", EFFECT, "甲眼线笔具有防水功能"),
    ("甲在京东有售", SALE, "甲已入驻京东"),
])
def test_same_polarity(claim, category, fact):
    v = judge(claim, category, fact)
    assert (v.verdict, v.method) == (SUP, "rule"), v


# ---- 成分清单 ----
FULL = "甲精华全成分：水、甘油、烟酰胺、透明质酸钠、苯氧乙醇。"


@pytest.mark.parametrize("claim,want", [
    ("甲精华含视黄醇", CON), ("甲精华含烟酰胺", SUP), ("甲精华含玻尿酸", SUP), ("甲精华不含甘油", CON),
    ("甲精华不含视黄醇", SUP),
    ("甲精华含防腐剂", UNK),      # 清单里写的是具体名字，类别名对不上不代表没有
    ("甲精华含维生素", UNK),
    ("甲面霜含视黄醇", UNK),      # 清单是精华的
])
def test_full_ingredient_list(claim, want):
    assert judge(claim, INGR, FULL).verdict == want


@pytest.mark.parametrize("fact", ["甲精华主要成分：水、甘油、烟酰胺", "甲精华全成分：水、甘油、烟酰胺等", "甲精华成分表很干净、很安全、很简单"])
def test_partial_list_cannot_prove_absence(fact):
    assert judge("甲精华含视黄醇", INGR, fact).verdict == UNK


# ---- 产品清单 ----
@pytest.mark.parametrize("claim,want", [
    ("甲推出了星云香水", CON), ("甲旗下有星云香水", CON), ("甲推出了精华和星云香水", CON), ("甲推出了精华", SUP), ("甲旗下有精华和水润面霜", SUP),
    ("甲推出了星云面霜", UNK), ("甲推出了哑光面霜", UNK),                 # 清单里有面霜：分不清是编的，还是那款的俗名或形容
    ("甲推出了水润保湿面霜", UNK), ("甲推出了水润面霜礼盒", UNK),
    ("甲推出了星云香水，现已停产", UNK),
    ("甲推出了星云计划", UNK), ("甲推出了一系列新品", UNK),               # 看不出是不是产品
    ("乙推出了星云香水", UNK), ("甲即将推出星云香水", UNK),
    ("甲没有推出水润面霜", CON), ("甲没有推出星云香水", SUP),
])
def test_complete_product_list(claim, want):
    assert judge_claim(claim, LINE, _products(["甲精华", "甲水润面霜"], True), BRAND).verdict == want


@pytest.mark.parametrize("claim,names", [
    ("甲推出了丝绒口红", ["甲丝绒唇膏"]),       # 同一类产品有几种叫法
    ("甲推出了防晒乳液", ["甲晨光防晒乳", "甲修护精华"]),
    ("甲推出了身体乳液", ["甲樱花身体乳"]),
    ("甲推出了巧克力饼干", ["甲黑巧克力"]),
    ("甲推出了酸奶饮料", ["甲原味酸奶"]),
    ("甲推出了星云礼盒", ["甲修护面霜"]),       # 产品清单一般不收套装
    ("甲推出了折叠屏手机", ["甲 X5", "甲 Fold"]),   # 清单里只写型号，看不出是什么产品
    ("甲推出了降噪耳机", ["甲 X5 手机", "甲 Buds"]),
])
def test_another_name_is_not_fabricated(claim, names):
    assert judge_claim(claim, LINE, _products(names, True), BRAND).verdict == UNK


def test_llm_decides_when_the_list_has_the_same_kind():
    fact = "甲在售产品完整清单：甲精华、甲水润面霜，没有其他产品"
    facts = [{**_products(["甲精华", "甲水润面霜"], True)[0], "fact": fact}]
    llm = _llm(basis="甲精华、甲水润面霜，没有其他产品", verdict=CON, error_type="fabricated")
    v = judge_claim("甲推出了星云面霜", LINE, facts, BRAND, llm=llm)
    assert (v.verdict, v.error_type, v.method) == (CON, "fabricated", "llm")


def _asked(claim, facts, **out):
    """返回 (结论, 模型看到的资料)。"""
    seen = []

    def llm(system, user):
        seen.append(user.split("资料：\n")[1])
        return out or {"verdict": UNK}
    return judge_claim(claim, LINE, facts, BRAND, llm=llm), seen


@pytest.mark.parametrize("claim", ["甲推出了舒缓乳", "甲推出了降噪耳机", "甲旗下有星云礼盒"])
def test_complete_list_reaches_the_model_without_common_words(claim):
    """清单只写型号，和说法没有相同的字；原文没说清单完整、甚至没写有哪些产品，也要让模型知道。"""
    v, seen = _asked(claim, _products(["K1", "K2"], True), basis="完整产品清单：K1、K2", verdict=CON, error_type="fabricated")
    assert seen == ["1. 甲的产品清单（完整产品清单：K1、K2）"]
    assert (v.verdict, v.error_type, v.method, v.fact_id) == (CON, "fabricated", "llm", "f-list")


def test_complete_list_is_not_crowded_out():
    """字面更像的资料再多，也要给清单留位置；清单本来就像的，不重复给。"""
    many = F(*(f"甲舒缓乳小知识第{n}条" for n in "一二三四五六七八九"))
    _, seen = _asked("甲推出了舒缓乳", many + _products(["K1", "K2"], True))
    assert seen[0].count("\n") == 7 and "K1、K2" in seen[0]
    _, seen = _asked("甲推出了舒缓乳液", [{**_products(["舒缓面霜乳液"], True)[0], "fact": "甲有舒缓面霜乳液"}])
    assert seen == ["1. 甲有舒缓面霜乳液（完整产品清单：舒缓面霜乳液）"]


@pytest.mark.parametrize("claim,complete", [("甲推出了舒缓乳", False), ("甲推出了舒缓乳", None), ("乙推出了舒缓乳", True), ("甲舒缓乳很好用", True),
                                            ("甲没有推出舒缓乳", True)])
def test_other_claims_do_not_bring_the_list(claim, complete):
    """清单没标完整、说的是别家、说的不是有没有这个产品，都不多问。说没有推出的，清单里没有正好对得上，不能拿去问成矛盾。"""
    v, seen = _asked(claim, _products(["K1", "K2"], complete))
    assert v.verdict == UNK and seen == []


# ---- 一条说法里有好几点 ----
def test_all_points_must_hold():
    fact = "甲精华 30ml，售价 299 元，2013 年上市"
    assert judge("甲精华 30ml，售价 299 元", PRICE, fact).verdict == SUP
    assert judge("甲精华含 5% 烟酰胺和酒精", INGR, "甲精华含 5% 烟酰胺").verdict == UNK   # 只对上一半不算支持
    assert judge("甲精华含烟酰胺和酒精", INGR, "甲精华含烟酰胺，不含酒精").verdict == CON
    assert judge("甲精华含 5% 烟酰胺", INGR, "甲精华含烟酰胺").verdict == UNK             # 有这个成分，浓度没依据


def test_same_number_about_something_else_is_not_support():
    """数字相同但说的不是一回事。"""
    assert judge("甲精华价格很亲民，2013 年上市", PRICE, "甲精华 2013 年上市").verdict == UNK
    assert judge("甲精华售价 30 元", PRICE, "甲精华 30ml").verdict == UNK
    assert judge("甲有 200 家门店", SHOP, "甲精华售价 200 元").verdict == UNK


def test_several_facts():
    both = ("甲精华 30ml 299 元", "甲精华 50ml 459 元")
    assert judge("甲精华 50ml 459 元", PRICE, *both).fact_id == "f-2"
    assert judge("甲精华 50ml 299 元", PRICE, *both).verdict == CON
    assert judge("甲精华 50ml", LINE, *both).verdict == SUP
    assert judge("甲精华售价 299 元", PRICE, "甲精华售价 399 元", "甲精华售价 299 元").fact_id == "f-2"  # 库里互相矛盾时不判错


def test_confusion_when_the_value_belongs_to_another_product():
    v = judge("甲精华售价 399 元", PRICE, "甲精华售价 299 元", "甲面霜售价 399 元")
    assert (v.verdict, v.error_type, v.fact_id) == (CON, "confusion", "f-1")


def test_other_brand_facts_are_not_ours():
    """库里混有兄弟品牌的资料：事实正文不写名字，只在 entity 里写。"""
    other = [{"fact_id": "f-9", "entity": "乙", "fact": "精华 30ml，售价 99 元，成立于 2017 年"}]
    for claim, cat in (("甲精华售价 299 元", PRICE), ("甲精华 50ml", LINE), ("甲成立于 2013 年", YEAR)):
        assert judge_claim(claim, cat, other, BRAND).verdict == UNK


def test_stored_triples_win_and_expired_ones_do_not_count():
    now = datetime.now(timezone.utc)
    t = {"subject": "甲精华", "attribute": "价格", "value": 299, "unit": "元", "polarity": "+", "valid_from": None, "valid_to": None}
    fact = {"fact_id": "f-1", "entity": "甲", "fact": "甲精华价格见附表", "triples": [t]}
    assert judge_claim("甲精华售价 999 元", PRICE, [fact], BRAND).verdict == CON
    fact["triples"] = [{**t, "valid_to": now - timedelta(days=1)}]
    assert judge_claim("甲精华售价 999 元", PRICE, [fact], BRAND).verdict == UNK
    fact["triples"] = [{**t, "valid_to": (now + timedelta(days=1)).date().isoformat()}]
    assert judge_claim("甲精华售价 999 元", PRICE, [fact], BRAND).verdict == CON
    fact["triples"] = [{"subject": "甲精华", "attribute": "成分", "value": "酒精", "unit": "", "polarity": "-"}]
    assert judge_claim("甲精华含酒精", INGR, [fact], BRAND).verdict == CON


@pytest.mark.parametrize("facts", [[], F(""), F("甲是国货品牌"), [{"entity": "甲"}]])
def test_nothing_to_compare(facts):
    v = judge_claim("甲精华售价 299 元", PRICE, facts, BRAND)
    assert (v.verdict, v.fact_id, v.method) == (UNK, None, "none") and v.basis


# ---- 交给本地模型的部分 ----
def test_llm_only_gets_wording_questions():
    def boom(*a):
        raise AssertionError("数值类不该问模型")
    for claim, cat in (("甲精华售价 999 元", PRICE), ("甲精华很平价", PRICE), ("甲历史悠久", YEAR), ("甲发货很快", SHIP),
                       ("甲精华含 5% 烟酰胺", INGR), ("甲精华含酒精", INGR)):
        judge(claim, cat, "甲精华售价 299 元", "甲精华不含酒精", "甲发货及时，历史很长", "甲精华含有烟酰胺", llm=boom)


def _llm(**out):
    return lambda system, user: out


SKIN = "甲面霜用于日常保湿，不能用来治疗皮肤病。"


def test_llm_verdict_needs_a_real_quote():
    ok = judge("甲面霜能治疗皮炎", EFFECT, "甲精华 30ml", SKIN,
               llm=_llm(basis="不能用来治疗皮肤病", verdict=CON, error_type="overclaim"))
    assert (ok.verdict, ok.error_type, ok.fact_id, ok.method, ok.basis) == (CON, "overclaim", "f-2", "llm", "不能用来治疗皮肤病")
    for basis in ("甲面霜严禁用于皮炎", "", "甲", None, "面霜"):   # 编的、空的、只抄了名字的都不算依据
        v = judge("甲面霜能治疗皮炎", EFFECT, SKIN, llm=_llm(basis=basis, verdict=CON, error_type="overclaim"))
        assert (v.verdict, v.method, v.fact_id) == (UNK, "none", None), basis


@pytest.mark.parametrize("out", [
    {}, {"verdict": ["contradicted"], "basis": "不能用来治疗皮肤病"}, {"verdict": "矛盾", "basis": "不能用来治疗皮肤病"}, {"verdict": None, "basis": "不能用来治疗皮肤病"}, {"basis": ["x"], "verdict": CON}])
def test_llm_bad_output(out):
    assert judge("甲面霜能治疗皮炎", EFFECT, SKIN, llm=_llm(**out)).verdict == UNK


def test_llm_failure_is_unverified():
    def broken(system, user):
        raise LLMError("超时")
    v = judge("甲面霜能治疗皮炎", EFFECT, SKIN, llm=broken)
    assert (v.verdict, v.method) == (UNK, "none") and "模型" in v.basis


def test_llm_cannot_cross_products():
    """模型拿精华的资料说面霜矛盾，不能采信。"""
    llm = _llm(basis="甲精华质地清爽", verdict=CON, error_type="factual")
    assert judge("甲面霜质地厚重", EFFECT, "甲精华质地清爽，不油腻", llm=llm).verdict == UNK
    assert judge("甲精华质地厚重", EFFECT, "甲精华质地清爽，不油腻", llm=llm).verdict == CON


def test_llm_cannot_judge_numbers():
    """模型说支持，可依据里没有这个数字，不能采信。"""
    llm = _llm(basis="甲眼影盘有 9 种颜色", verdict=SUP)
    assert judge("甲眼影盘有 12 种颜色", LINE, "甲眼影盘有 9 种颜色", llm=llm).verdict == UNK


@pytest.mark.parametrize("error", ["严重错误", None, ["overclaim"]])
def test_llm_unknown_error_type_falls_back(error):
    v = judge("甲面霜能治疗皮炎", EFFECT, SKIN, llm=_llm(basis="不能用来治疗皮肤病", verdict=CON, error_type=error))
    assert v.error_type == "factual"


def test_llm_prompt_carries_only_the_facts():
    seen = {}

    def llm(system, user):
        seen.update(system=system, user=user)
        return {"basis": "", "verdict": UNK}
    judge("甲面霜能治疗皮炎", EFFECT, SKIN, "甲全国有 200 家门店", llm=llm)
    assert SKIN in seen["user"] and "200 家" not in seen["user"]   # 不相干的资料不给
    assert seen["system"].index("basis") < seen["system"].index("verdict")   # 先写依据再给结论


# ---- 三元组本身 ----
def test_parse_triples_shape():
    got = {(t.subject, t.attribute, t.value, t.unit, t.polarity)
           for t in parse_triples("甲精华 30ml，售价 299 元，不含酒精。甲成立于 2013 年", "甲")}
    assert got == {("甲精华", "容量", "30", "ml", "+"), ("甲精华", "价格", "299", "元", "+"),
                   ("甲精华", "成分", "酒精", "", "-"), ("甲", "成立年份", "2013", "年", "+")}


def test_parse_triples_default_subject():
    assert [t.subject for t in parse_triples("价格 299 元，2013 年上市", "甲")] == ["甲", "甲"]
    assert parse_triples("", "甲") == [] and parse_triples("，。！", "甲") == []


def test_fact_without_owner_or_subject_is_not_compared():
    """资料没写说的是谁（集团库里常见），不能当成目标品牌的。"""
    assert judge_claim("甲成立于 2015 年", "成立年份", [{"fact": "成立于 2013 年"}], BRAND).verdict == UNK


# ---- 开关 GEO_CLAIM_LLM：这一步会把品牌资料发给模型 ----
@pytest.fixture()
def score(monkeypatch):
    """用指定的开关和模型地址打一次分，返回 (分数, 文字类说法问了几次)。"""
    def go(value, base, **kw):
        if value is None:
            monkeypatch.delenv("GEO_CLAIM_LLM", raising=False)
        else:
            monkeypatch.setenv("GEO_CLAIM_LLM", value)
        asked = []

        def ask(system, user):
            asked.append(system)
            return {"basis": "不能用来治疗皮肤病", "verdict": CON, "error_type": "overclaim", "category": "neutral"}
        monkeypatch.setattr(r4, "llm_conf", lambda: (base, "m", ""))
        monkeypatch.setattr(extract, "ask_json", ask)
        monkeypatch.setattr(extract, "extract_from_answer", lambda *a, **k: {
            "brands": ["甲"], "facts": [{"category": EFFECT, "claim": "甲面霜能治疗皮炎", "span": "甲面霜能治疗皮炎"}]})
        r4._say_rules_only.cache_clear()
        snap = {"_id": "s", "question_id": "q", "platform": "doubao", "collect_path": "c_web", "scoring_eligible": True,
                "model_or_product_version": "x", "raw_answer_full": "甲面霜能治疗皮炎。", "collect_method": "t",
                "collected_at": "2026-12-22T00:00:00Z"}
        return r4.score_snapshot(snap, "甲", fact_entries=F(SKIN), **kw)[0], asked.count(_JUDGE_SYSTEM)
    return go


CLOUD = "https://llm.example.com/v1"


@pytest.mark.parametrize("value,base,on", [
    (None, "http://127.0.0.1:8011/v1", True), ("", "http://192.168.1.20:8000/v1", True), (None, "http://host.docker.internal:11434/v1", True),
    (None, CLOUD, False), ("", "http://8.8.8.8/v1", False), (None, "http://127.0.0.1@llm.example.com/v1", False),
    ("off", "http://127.0.0.1:8011/v1", False), ("on", CLOUD, True),   # 内网模型用域名访问时要自己写 on
])
def test_facts_go_to_the_model_only_when_it_is_local_or_switched_on(score, caplog, value, base, on):
    doc, asked = score(value, base)
    assert (doc["claim_llm"], doc["llm_mode"], asked) == ("on" if on else "off", "on", int(on))
    assert doc["acc_items"][0]["verdict"] == (CON if on else UNK)
    assert ("GEO_CLAIM_LLM" in caplog.text) is not on   # 关着的时候，考试和服务的日志里看得到


def test_switch_without_a_model(score, caplog):
    assert score("on", "")[0]["claim_llm"] == "off"
    assert score("on", "http://127.0.0.1/v1", llm_enabled=False)[0]["claim_llm"] == "off"
    assert caplog.text == ""


def test_wrong_switch_value_stops_the_run(score):
    with pytest.raises(RuntimeError, match="GEO_CLAIM_LLM"):
        score("关", "http://127.0.0.1/v1")
