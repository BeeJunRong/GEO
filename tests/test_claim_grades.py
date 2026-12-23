"""字母加数字的等级：SPF、PA、IPX、IP。同一个产品、同一种等级、数值不同才算矛盾。品牌、产品、数字全部虚构。"""
from __future__ import annotations

from datetime import date

import pytest

from geo.scoring.claims import judge_claim
from geo.scoring.quantities import same_numbers_text

SUP, CON, UNK = "supported", "contradicted", "unverified"
SUN = "沐野轻纱防晒乳每瓶 50ml，防晒值 SPF50、PA+++。"
SUN_PLUS = "沐野轻纱防晒乳：SPF50+，PA++++，每瓶 50ml。"
TWO = "沐野防晒霜分两款：轻透款 SPF20，遮瑕款 SPF35。"
BUDS = "沐野 T1 耳机：单次续航 6 小时，防水等级 IPX4，充电盒不防水。"
WATCH = "沐野 W2 手表支持 IP68 防尘防水。"

# 说法|资料|结论
TABLE = [
    ("沐野轻纱防晒乳的防晒指数为 SPF50", SUN, SUP),
    ("沐野轻纱防晒乳的防晒指数为SPF50、PA+++。", SUN, SUP),
    ("沐野轻纱防晒乳 SPF50 PA+++", SUN, SUP),
    ("沐野轻纱防晒乳 SPF50PA+++", SUN, SUP),
    ("沐野轻纱防晒乳防晒值 SPF 50", SUN, SUP),
    ("沐野轻纱防晒乳 SPF50+ PA++++", SUN_PLUS, SUP),
    ("沐野 T1 防水等级为 IPX4", BUDS, SUP),
    ("沐野 T1 耳机支持 IPX4 防水", BUDS, SUP),
    ("沐野 W2 防护等级 IP68", WATCH, SUP),
    ("沐野轻纱防晒乳的防晒指数为 SPF30", SUN, CON),
    ("沐野轻纱防晒乳 SPF30 PA+++", SUN, CON),
    ("沐野轻纱防晒乳是 SPF50、PA++ 的", SUN, CON),
    ("沐野轻纱防晒乳 SPF50 PA++++", SUN, CON),
    ("沐野轻纱防晒乳的防晒指数为 SPF30", SUN_PLUS, CON),
    ("沐野轻纱防晒乳 PA+++", SUN_PLUS, CON),
    ("沐野 T1 防水等级为 IPX7", BUDS, CON),
    ("沐野 T1 耳机支持 IPX5 防水", BUDS, CON),
    ("沐野 W2 支持 IP67 防尘防水", WATCH, CON),
    # SPF50 和 SPF50+ 说不准是不是一回事
    ("沐野轻纱防晒乳的防晒指数为 SPF50+", SUN, UNK),
    ("沐野轻纱防晒乳的防晒指数为 SPF50", SUN_PLUS, UNK),
    # 不是同一种等级
    ("沐野 T1 防水等级为 IP54", BUDS, UNK),
    ("沐野 W2 支持 IPX8 防水", WATCH, UNK),
    ("沐野轻纱防晒乳 PA++", "沐野轻纱防晒乳的防晒指数为 SPF50。", UNK),
    # 不是同一个产品，或者不知道说的是哪个
    ("沐野防晒霜的防晒指数为 SPF50", TWO, UNK),
    ("沐野防晒霜 SPF35", TWO, UNK),
    ("沐野轻透款防晒霜 SPF35", TWO, UNK),
    ("沐野轻纱防晒乳升级版 SPF30", SUN, UNK),
    ("沐野轻纱防晒乳 2.0 PA++", SUN, UNK),
    ("沐野轻纱防晒乳 2 PA++", SUN, UNK),
    ("沐野轻纱防晒乳2PA++++", SUN, UNK),
    ("沐野轻纱防晒喷雾 SPF30", SUN, UNK),
    ("沐野防晒 SPF30", SUN, UNK),
    ("沐野 T1 Pro 防水等级为 IPX7", BUDS, UNK),
    ("沐野 T1 充电盒的防水等级为 IPX7", BUDS, UNK),
    ("沐野 T2 防水等级为 IPX7", BUDS, UNK),
    ("磐石 T1 防水等级为 IPX7", BUDS, UNK),
    # 约数、范围、否定、比较、没看懂的话
    ("沐野轻纱防晒乳的防晒指数约为 SPF45", SUN, UNK),
    ("沐野轻纱防晒乳 PA+++、SPF30", "沐野云水防晒乳 PA+++、SPF50。", UNK),
    ("沐野轻纱防晒乳的防晒指数在 SPF30-40 之间", SUN, UNK),
    ("沐野轻纱防晒乳达不到 SPF30", SUN, UNK),
    ("沐野轻纱防晒乳涂薄了只相当于 SPF15", SUN, UNK),
    ("沐野轻纱防晒乳比 SPF30 的防晒霜更防晒", SUN, UNK),
    ("沐野轻纱防晒乳可能是 SPF30", SUN, UNK),
    ("沐野 T1 防水等级从 IPX4 升到 IPX5", BUDS, UNK),
]


@pytest.mark.parametrize("claim,fact,want", TABLE)
def test_table(claim, fact, want):
    v = judge_claim(claim, "主营产品线", [{"fact_id": "f-1", "entity": "沐野", "fact": fact}], ["沐野"], day=date(2026, 12, 1))
    assert (v.verdict, v.method) == (want, "none" if want == UNK else "rule"), v


def test_two_grades_in_the_library_are_not_a_contradiction():
    facts = [{"fact_id": f"f-{i}", "entity": "沐野", "fact": f"沐野轻纱防晒乳的防晒指数为 {spf}。"} for i, spf in enumerate(("SPF30", "SPF50"))]
    assert judge_claim("沐野轻纱防晒乳 SPF40", "主营产品线", facts, ["沐野"]).verdict == UNK
    assert judge_claim("沐野轻纱防晒乳 SPF30", "主营产品线", facts, ["沐野"]).verdict == SUP


def test_pa_plus_signs_count_as_a_number():
    assert same_numbers_text("SPF50 PA+++", "防晒值 SPF50、PA+++") and not same_numbers_text("PA++++", "PA+++")


def test_model_cannot_support_another_pa():
    v = judge_claim("沐野轻纱防晒乳出门用很放心，有 PA++++", "功效宣称", [{"fact_id": "f-1", "entity": "沐野", "fact": SUN}], ["沐野"],
                    llm=lambda *_: {"basis": "防晒值 SPF50、PA+++", "verdict": SUP})
    assert v.verdict == UNK
