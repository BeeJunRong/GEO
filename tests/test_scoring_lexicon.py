"""词表兜底：只看提到品牌的句子，否定先判；读不准就是没测到，不猜。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from geo.scoring.lexicon import recommend_by_lexicon
from geo.scoring.r4 import _category_cands

A = ["甲品牌", "甲"]


@pytest.mark.parametrize("text,want", [
    # 否定先判
    ("不推荐甲品牌。", "negative"),
    ("不太推荐甲。", "negative"),
    ("甲并不值得推荐。", "negative"),
    ("不建议考虑甲。", "negative"),
    ("敏感肌慎选甲。", "negative"),
    ("甲踩过雷，别买。", "negative"),
    ("不是很推荐甲", "negative"),
    # 否定的是别的品牌
    ("不推荐乙，推荐甲。", "recommend"),
    ("不推荐乙而推荐甲。", "recommend"),
    ("推荐甲，不推荐乙。", "recommend"),
    ("甲值得推荐，乙不推荐。", "recommend"),
    ("推荐甲。不推荐乙。", "recommend"),
    ("不推荐乙和甲。", "negative"),
    # “不是首选”不能算首选，也不等于劝退
    ("甲不是首选。", None),
    ("甲算不上首选，也可以买。", "backup"),
    ("首选不是甲。", None),
    # 正常的几档
    ("首选甲。", "first"),
    ("甲是首选品牌。", "first"),
    ("甲是敏感肌的首选。", "first"),
    ("强烈推荐甲！", "first"),
    ("非常推荐甲。", "recommend"),
    ("特别推荐甲。", "recommend"),
    ("甲推荐给油皮。", "recommend"),
    ("甲也不错，值得推荐。", "recommend"),
    ("甲可以作为备选。", "backup"),
    ("甲是一个彩妆品牌。", None),
    ("性价比方面推荐性价比高的甲。", "recommend"),
    ("想要不含酒精推荐甲。", "recommend"),
    ("甲能避免晕染。", None),
    # 推荐的是别人
    ("首选乙，甲是国货品牌。", None),
    ("甲之外，首选乙。", None),
    ("比起甲，更推荐乙。", None),
    ("比起甲更推荐乙。", None),
    ("强烈推荐乙。甲是国货品牌。", None),
    ("甲口碑一般，乙值得推荐。", None),
    # 问句和双重否定读不准
    ("要不要推荐甲？", None),
    ("是否推荐甲要看肤质。", None),
    ("并不是不推荐甲。", None),
    ("没有理由不推荐甲。", None),
    ("没有人不推荐甲。", None),
    ("没人推荐甲。", "negative"),
    ("别人推荐甲。", "recommend"),
    ("不得不推荐甲。", None),
    ("不要买到假的甲。", None),
    # 拿甲做比较、找甲的替代品，推荐的是别人
    ("比甲更值得推荐的是乙。", None),
    ("甲平替推荐：乙、丙。", None),
    ("推荐甲的平替乙。", None),
    ("推荐甲的竞品乙。", None),
])
def test_only_sentences_about_the_brand(text, want):
    assert recommend_by_lexicon(text, A)[0] == want


def test_brand_not_in_text_is_unreadable():
    assert recommend_by_lexicon("首选乙，强烈推荐。", A)[0] == None


def test_excluded_word_is_not_the_brand():
    """剔除词里的品牌名不算：推荐的是「甲云」，不是「甲」。"""
    assert recommend_by_lexicon("推荐甲云。甲手机一般。", ["甲"], ["甲云"])[0] == None


@pytest.mark.parametrize("text,want", [
    ("值得推荐。", "recommend"), ("不推荐。", "negative"), ("首选。", "first"), ("一般。", None), ("", None)])
def test_without_brand_words_reads_whole_text(text, want):
    assert recommend_by_lexicon(text)[0] == want


def test_evidence_names_the_hit_word():
    assert "不推荐" in recommend_by_lexicon("不推荐甲。", A)[1]


# ---- 库里有没有这一类：关键词要跟得上抽取提示词写的范围，认不出就会往待补事实里写错「知识库缺…」----
@pytest.mark.parametrize("category,fact", [
    ("主营产品线", "甲精华容量 50ml"), ("主营产品线", "续航 30 小时，支持降噪"), ("主营产品线", "总部在杭州，有自己的工厂"), ("主营产品线", "获得红点奖"),
    ("主营产品线", "甲标准版 5 人起售"), ("主营产品线", "甲整机质保 2 年"), ("主营产品线", "甲薄云防晒乳为 SPF50、PA+++"),
    ("功效宣称", "适合敏感肌"), ("功效宣称", "能淡化细纹"), ("功效宣称", "甲猫粮不能预防或治疗泌尿疾病"),
    ("成分", "含烟酰胺，不含酒精"), ("成分", "甲帐篷使用无氟防水涂层"), ("渠道", "在京东和天猫能买到"), ("服务网点", "3 家维修点"),
    ("交期", "48 小时内发出"), ("交期", "甲私有化部署的交付周期是 6 周"), ("成立年份", "甲软件 2017 年上线"), ("价格区间", "标准版不收费"),
])
def test_library_has_this_category(category, fact):
    assert _category_cands(category, [{"fact": fact}], [])


def test_hard_set_libraries_have_the_cited_categories():
    """标准答案在一个品牌的库里引用过这一类资料，就该认得出库里有这一类。"""
    data = Path(__file__).parent / "data"
    libraries = [v["facts"] for v in json.loads((data / "gold_hard_facts.json").read_text(encoding="utf-8"))]
    items = [json.loads(line) for line in (data / "gold_hard.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    cited = {(c["category"], c["fact_id"]) for i in items for c in i["gold"]["facts"] or [] if c.get("fact_id")}
    missing = {(facts[0]["entity"], c) for facts in libraries for c, i in cited
               if any(f["fact_id"] == i for f in facts) and not _category_cands(c, facts, [facts[0]["entity"]])}
    assert len(cited) > 40 and missing == set()


@pytest.mark.parametrize("category,fact", [
    ("成分", "甲精华售价 299 元"), ("成分", "甲成立于 2013 年"), ("价格区间", "甲精华不含酒精"), ("交期", "甲在全国有 200 家门店"),
    ("服务网点", "甲 48 小时内发货"), ("渠道", "甲精华含烟酰胺"), ("功效宣称", "甲成立于 2013 年"), ("成立年份", "甲精华售价 299 元"),
    ("主营产品线", "甲在京东有售"), ("主营产品线", "甲成立于 2013 年"),
])
def test_library_lacks_this_category(category, fact):
    """真缺的照样要提醒补。"""
    assert not _category_cands(category, [{"fact": fact}], [])
