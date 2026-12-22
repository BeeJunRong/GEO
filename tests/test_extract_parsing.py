"""抽取校验层测试：原文子串校验、渠道/平台剔除、产品剔除词、去重、事实点字段。"""
from __future__ import annotations

from geo.scoring.extract import _SYSTEM, _validate
from geo.scoring.lexicon import ACC_CATEGORIES

ANSWER = ("首推华为 Mate 70，京东与 App Store 好评居多；小米 15 也是备选。"
          "华为影像XMAGE进步明显，但小米在抖音营销更猛。再次提到华为。")


def test_brand_substring_and_dedup() -> None:
    out = _validate({"brands": ["华为", "华为", "不存在的牌子", "小米 15"], "facts": []}, ANSWER)
    assert out["brands"] == ["华为", "小米 15"]  # 非原文子串剔除、精确去重


def test_channel_platform_filtered() -> None:
    out = _validate({"brands": ["京东", "App Store", "华为", "抖音"], "facts": []}, ANSWER)
    assert out["brands"] == ["华为"]  # 渠道/平台词剔除


def test_product_exclude_words() -> None:
    out = _validate({"brands": ["华为", "小米"], "facts": []}, ANSWER, exclude_words=["小米"])
    assert out["brands"] == ["华为"]  # 产品级剔除词叠加词表兜底


def test_fact_validation() -> None:
    facts = [
        {"category": "功效宣称", "claim": "影像进步", "span": "华为影像XMAGE进步明显"},
        {"category": "瞎编类", "claim": "x", "span": "华为影像XMAGE进步明显"},
        {"category": "价格区间", "claim": "编造价格", "span": "原文没有的片段"},
        {"category": "主营产品线", "claim": "", "span": "小米 15"},
    ]
    out = _validate({"brands": [], "facts": facts}, ANSWER)
    assert len(out["facts"]) == 2
    assert out["facts"][0]["category"] == "功效宣称"
    assert out["facts"][1]["claim"] == "小米 15"  # claim 缺失回退 span


def test_non_string_entries_dropped() -> None:
    out = _validate({"brands": [None, 123, " 华为 ", ""], "facts": ["x", 7]}, ANSWER)
    assert out["brands"] == ["华为"]
    assert out["facts"] == []


def test_prompt_explains_every_category() -> None:
    """只给类别名，模型会漏掉很多：练习份 436 条说法，写清每类包含什么之后，对上的从 162 条升到 268 条。"""
    explained = [line[2:].split("：")[0] for line in _SYSTEM.splitlines() if line.startswith("- ")]
    assert explained == list(ACC_CATEGORIES)
