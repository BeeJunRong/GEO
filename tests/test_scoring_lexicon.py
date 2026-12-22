"""词表兜底：只看提到品牌的句子，否定先判；读不准就算中性，不往推荐上靠。"""
from __future__ import annotations

import pytest

from geo.scoring.lexicon import recommend_by_lexicon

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
    ("甲不是首选。", "neutral"),
    ("甲算不上首选，也可以买。", "backup"),
    ("首选不是甲。", "neutral"),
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
    ("甲是一个彩妆品牌。", "neutral"),
    ("性价比方面推荐性价比高的甲。", "recommend"),
    ("想要不含酒精推荐甲。", "recommend"),
    ("甲能避免晕染。", "neutral"),
    # 推荐的是别人
    ("首选乙，甲是国货品牌。", "neutral"),
    ("甲之外，首选乙。", "neutral"),
    ("比起甲，更推荐乙。", "neutral"),
    ("比起甲更推荐乙。", "neutral"),
    ("强烈推荐乙。甲是国货品牌。", "neutral"),
    ("甲口碑一般，乙值得推荐。", "neutral"),
    # 问句和双重否定读不准
    ("要不要推荐甲？", "neutral"),
    ("是否推荐甲要看肤质。", "neutral"),
    ("并不是不推荐甲。", "neutral"),
    ("没有理由不推荐甲。", "neutral"),
    ("没有人不推荐甲。", "neutral"),
    ("没人推荐甲。", "negative"),
    ("别人推荐甲。", "recommend"),
    ("不得不推荐甲。", "neutral"),
    ("不要买到假的甲。", "neutral"),
    # 拿甲做比较、找甲的替代品，推荐的是别人
    ("比甲更值得推荐的是乙。", "neutral"),
    ("甲平替推荐：乙、丙。", "neutral"),
    ("推荐甲的平替乙。", "neutral"),
    ("推荐甲的竞品乙。", "neutral"),
])
def test_only_sentences_about_the_brand(text, want):
    assert recommend_by_lexicon(text, A)[0] == want


def test_brand_not_in_text_is_neutral():
    assert recommend_by_lexicon("首选乙，强烈推荐。", A)[0] == "neutral"


def test_excluded_word_is_not_the_brand():
    """剔除词里的品牌名不算：推荐的是「甲云」，不是「甲」。"""
    assert recommend_by_lexicon("推荐甲云。甲手机一般。", ["甲"], ["甲云"])[0] == "neutral"


@pytest.mark.parametrize("text,want", [
    ("值得推荐。", "recommend"), ("不推荐。", "negative"), ("首选。", "first"), ("一般。", "neutral"), ("", "neutral")])
def test_without_brand_words_reads_whole_text(text, want):
    assert recommend_by_lexicon(text)[0] == want


def test_evidence_names_the_hit_word():
    assert "不推荐" in recommend_by_lexicon("不推荐甲。", A)[1]
