"""品牌级的承诺（质保、发货、试用、起售、退换）能不能管到具体产品。品牌、产品、数字全部虚构。"""
from __future__ import annotations

from datetime import date

import pytest

from geo.scoring.claims import judge_claim

SUP, CON, UNK = "supported", "contradicted", "unverified"
DAY = date(2026, 12, 1)
PRODUCTS = {"products": ["K1 咖啡机", "K2 咖啡机", "岚屿 2 磨豆机"], "product_list_complete": True}
BASE = ("沐野 K1 咖啡机：水压 9 帕，重量 4 千克，不锈钢锅体。", "沐野 K2 咖啡机：水压 15 帕，重量 5 千克。")
WARRANTY = "沐野整机质保 2 年，磨盘质保 6 个月。"


def judge(claim: str, *facts: str, category: str = "主营产品线", llm=None, brand: str = "沐野"):
    rows = [{"fact_id": f"f-{i}", "entity": brand, "fact": f} for i, f in enumerate((*facts, *BASE), 1)]
    rows.append({"fact_id": "f-list", "entity": brand, "fact": "沐野在售产品：K1 咖啡机、K2 咖啡机、岚屿 2 磨豆机。", **PRODUCTS})
    return judge_claim(claim, category, rows, ["沐野"], llm=llm, day=DAY)


# 说法|资料|结论。类别不写就是主营产品线
TABLE = [
    ("沐野 K1 质保 2 年", ("沐野质保 2 年。",), SUP),
    ("沐野 K1 提供 2 年质保", ("沐野质保 2 年。",), SUP),
    ("沐野 K1 整机质保 2 年", (WARRANTY,), SUP),
    ("沐野 K1 的磨盘质保 6 个月", (WARRANTY,), SUP),
    ("沐野岚屿 2 可以免费试用 14 天", ("沐野免费试用期为 14 天。",), SUP),
    ("沐野 K1 咖啡机质保 2 年", ("沐野咖啡机质保 2 年。",), SUP),
    ("沐野 K1 质保 5 年", ("沐野质保 2 年。",), CON),
    ("沐野 K1 提供 5 年质保", ("沐野质保 2 年。",), CON),
    ("沐野 K1 整机质保 1 年", (WARRANTY,), CON),
    ("沐野 K1 的磨盘质保 2 年", (WARRANTY,), CON),
    ("沐野岚屿 2 有 35 天免费试用", ("沐野免费试用期为 14 天。",), CON),
    ("沐野 K1 质保 5 年", ("沐野咖啡机质保 2 年。",), CON),
    ("沐野 K1 提供 5 年质保", ("沐野咖啡机质保 2 年。",), CON),
    ("沐野 K1 享有 2 年质保", ("沐野咖啡机质保 2 年。",), SUP),
    ("沐野 K1 质保 1 年", ("沐野质保 3 年，2024 年以前购买的质保 1 年。",), CON),
    ("沐野 K1 付款后 24 小时内发货", ("沐野在付款后 72 小时内发货。",), CON),
    ("沐野 K1 付款后 72 小时内发货", ("沐野在付款后 72 小时内发货。",), SUP),
    # 这个产品，或者别的产品，有自己的规定
    ("沐野 K1 质保 2 年", ("沐野质保 2 年。", "沐野 K1 质保 5 年。"), CON),
    ("沐野 K1 质保 5 年", ("沐野质保 2 年。", "沐野 K1 质保 5 年。"), SUP),
    ("沐野 K1 质保 2 年", ("沐野质保 2 年。", "沐野 K2 质保 5 年。"), UNK),
    ("沐野 K1 质保 5 年", ("沐野质保 2 年。", "沐野 K2 质保 5 年。"), UNK),
    ("沐野 K1 质保 5 年", ("沐野质保 2 年，K1 质保时间更长。",), UNK),
    ("沐野岚屿 2 质保 5 年", ("沐野咖啡机质保 2 年。",), UNK),
    ("沐野岚屿 2 质保 2 年", ("沐野咖啡机质保 2 年。",), UNK),
    # 资料写了只适用于某些产品、某些情况
    ("沐野 K1 质保 5 年", ("沐野商用款质保 2 年。",), UNK),
    ("沐野 K1 质保 2 年", ("沐野部分产品质保 2 年。",), UNK),
    ("沐野 K1 质保 5 年", ("沐野质保 2 年，定制产品除外。",), UNK),
    ("沐野 K1 质保 5 年", ("沐野官网订单质保 2 年。",), UNK),
    ("沐野 K1 质保 5 年", ("沐野质保 2 年，会员延长到 5 年。",), UNK),
    ("沐野 K1 可以免费试用 30 天", ("沐野新客免费试用期为 14 天。",), UNK),
    ("沐野 K1 付款后 24 小时内发货", ("沐野现货付款后 72 小时内发货，预售款 15 天内发货。",), UNK),
    # 说的是另一款，或者带着没看懂的条件
    ("沐野 K1 Pro 质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K3 质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 翻新机质保 6 个月", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 商用版质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 的锅体质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 加钱可以质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 比磐石 M3 的质保多 1 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 和 K2 质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 注册后质保 5 年", ("沐野质保 2 年。",), UNK),
    ("沐野 K1 以前质保 1 年", ("沐野质保 2 年。",), UNK),
    ("磐石 K1 质保 5 年", ("沐野质保 2 年。",), UNK),
    # 价格、参数、成分不能这样推
    ("沐野岚屿 2 重 3 千克", ("沐野重 2 千克。",), UNK),
    ("沐野岚屿 2 噪音 70 分贝", ("沐野噪音 50 分贝。",), UNK),
    ("沐野岚屿 2 含塑化剂", ("沐野不含塑化剂。",), UNK),
    ("沐野岚屿 2 起售价 99 元", ("沐野起售价 299 元。",), UNK),
]


@pytest.mark.parametrize("claim,facts,want", TABLE)
def test_table(claim, facts, want):
    v = judge(claim, *facts)
    assert (v.verdict, v.method) == (want, "none" if want == UNK else "rule"), v


def test_price_is_not_a_promise():
    assert judge("沐野岚屿 2 起售价 99 元", "沐野起售价 299 元。", category="价格区间").verdict == UNK


def test_model_may_use_the_brands_promise():
    """没有数字的承诺交给模型，也能拿品牌级的资料当依据；有别的产品规定的不行。"""
    llm = lambda *_: {"basis": "沐野不支持上门退换", "verdict": CON, "error_type": "factual"}  # noqa: E731
    assert judge("沐野 K1 可以申请上门退换货", "沐野不支持上门退换。", llm=llm).verdict == CON
    assert judge("沐野 K1 可以申请上门退换货", "沐野不支持上门退换。", "沐野 K2 支持上门退换。", llm=llm).verdict == UNK
    assert judge("沐野 K1 Pro 可以申请上门退换货", "沐野不支持上门退换。", llm=llm).verdict == UNK


def test_checking_the_library_does_not_infer():
    """事实之间查冲突时不带类别：品牌质保 2 年、某款质保 5 年可以同时成立。"""
    assert judge("沐野 K1 质保 5 年", "沐野质保 2 年。", category="").verdict == UNK
