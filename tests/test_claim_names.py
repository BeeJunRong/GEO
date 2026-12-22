"""认产品：简称、部位写法能对到资料里的产品，很像但不是同一个的不能对。品牌、产品、数字全部虚构。

每一种新能判的情况，都在 UNKNOWN 里配了「很像，但不能判」的反例。
UNKNOWN 每条都问两遍：不给模型一遍；再给一个「每条资料都说矛盾、都说支持」的模型一遍，也必须判查不到。
"""
from __future__ import annotations

from datetime import date

import pytest

from geo.scoring.claims import judge_claim

SUP, CON, UNK = "supported", "contradicted", "unverified"
CATEGORY = {"价": "价格区间", "线": "主营产品线", "期": "交期", "成": "成分", "效": "功效宣称", "渠": "渠道"}
DAY = date(2026, 12, 1)

LIBRARY = {
    "沐野": (["沐野", "MUYE"], {"products": ["K1 咖啡机", "K2 咖啡机", "K1 Pro 咖啡机", "岚屿 2 磨豆机"], "product_list_complete": False}, """
沐野 K1 咖啡机：水压 9 帕，噪音 62 分贝，不锈钢锅体，机身没有屏幕。
沐野 K2 咖啡机：水压 15 帕，噪音 48 分贝，塑料锅体，机身有屏幕。
沐野 K1 Pro 咖啡机：水压 20 帕，陶瓷锅体。
沐野 K1 的底座支持自动除垢，不支持自动上水。
沐野 K1 现在售价 899 元。
沐野岚屿 2 磨豆机：重量 1.9 千克，刀盘是陶瓷的。
沐野岚屿 2 适合家用，不适合商用。
"""),
    "浮岑": (["浮岑"], {"products": ["松烟面霜", "鹤汀精华", "霁蓝洁面乳", "松果护手霜"], "product_list_complete": True}, """
浮岑松烟面霜：含神经酰胺，不含烟酰胺，每瓶 50ml。
浮岑松烟面霜 50ml 售价 259 元。
浮岑鹤汀精华：依克多因含量 3%，不含香精，每瓶 30ml。
浮岑霁蓝洁面乳不含皂基，适合敏感肌。
浮岑松果护手霜含乳木果油。
浮岑面霜属于普通化妆品，不能治疗皮肤病。
"""),
    "栈鹭": (["栈鹭", "ZHANLU"], {}, """
栈鹭标准版每人每月 18 元，专业版每人每月 35 元。
栈鹭专业版支持私有化部署，标准版只有云端版。
栈鹭标准版 5 人起售。
栈鹭专业版 50 人起售。
"""),
    "喵隐": (["喵隐"], {"products": ["冻干脆脆猫粮", "鳕鱼主食罐", "幼猫营养糕粮"], "product_list_complete": True}, """
喵隐冻干脆脆猫粮：粗蛋白 42%，鲜鸡肉含量 65%，不使用诱食剂。
喵隐鳕鱼主食罐每罐 85g。
喵隐幼猫营养糕粮：粗蛋白 40%，添加了益生菌。
喵隐猫粮是日常主粮，不能预防泌尿疾病。
"""),
}

# 说法|类别|品牌。规则自己就能判
SUPPORTED = """
喵隐冻干脆脆的粗蛋白含量为 42%|成|喵隐
喵隐冻干脆脆不使用诱食剂|成|喵隐
喵隐的猫用鳕鱼主食罐规格为 85g|线|喵隐
浮岑松烟不含烟酰胺|成|浮岑
浮岑鹤汀每瓶 30ml|线|浮岑
"""

CONTRADICTED = """
喵隐冻干脆脆的粗蛋白含量为 28%|成|喵隐
喵隐猫粮能预防泌尿疾病|效|喵隐
喵隐冻干脆脆的鲜鸡肉含量为 42%|成|喵隐
浮岑松烟含烟酰胺|成|浮岑
浮岑松烟 50ml 售价 359 元|价|浮岑
浮岑鹤汀每瓶 50ml|线|浮岑
沐野岚屿 2 非常适合商用|线|沐野
栈鹭专业版起售 5 人|线|栈鹭
"""

# 说法|类别|品牌|模型抄的依据|模型的结论。模型答对了，不能因为产品名写法不同就丢掉
WITH_MODEL = """
沐野 K1 的锅体材质是不锈钢|线|沐野|噪音 62 分贝，不锈钢锅体|supported
沐野 K1 机身前面有屏幕|线|沐野|机身没有屏幕|contradicted
沐野 K1 机身前面没有屏幕|线|沐野|沐野 K1 咖啡机：水压 9 帕，噪音 62 分贝，不锈钢锅体，机身没有屏幕。|supported
沐野岚屿 2 的刀盘材质是陶瓷|线|沐野|刀盘是陶瓷的|supported
喵隐冻干脆脆长期食用可以预防泌尿疾病|效|喵隐|喵隐猫粮是日常主粮，不能预防泌尿疾病。|contradicted
浮岑松烟面霜长期使用能治疗皮肤病|效|浮岑|不能治疗皮肤病|contradicted
有皮肤病的人坚持使用浮岑松烟面霜能治疗皮肤病|效|浮岑|不能治疗皮肤病|contradicted
栈鹭标准版可以装在自己的机房|线|栈鹭|标准版只有云端版|contradicted
"""

# 第四列是说法说的那个产品自己的资料里的字：这样的资料对不对得上由模型看，不在这里考
UNKNOWN = """
沐野 K1 Max 噪音 48 分贝|线|沐野
沐野 K1 Plus 噪音 48 分贝|线|沐野
沐野 K1 Lite 有屏幕|线|沐野
沐野 K1+ 有屏幕|线|沐野
沐野 K1（新款）有屏幕|线|沐野
浮岑鹤汀精华+ 的依克多因浓度是 3%|成|浮岑
浮岑鹤汀精华+ 的依克多因浓度是 5%|成|浮岑
浮岑松烟面霜青春版中的烟酰胺能提亮|效|浮岑
浮岑松烟面霜Pro的香味来自烟酰胺|效|浮岑
沐野岚屿 2 2.0只有 3 千克|线|沐野
沐野 K1 商用款有屏幕|线|沐野
沐野 K1 商用款的锅体是陶瓷的|线|沐野
沐野 K1 家用版支持自动上水|线|沐野
沐野 K1 无线版有屏幕|线|沐野
沐野 K1 不锈钢版有屏幕|线|沐野
浮岑松烟面霜升级版本身含烟酰胺|成|浮岑
浮岑松烟面霜升级版本身不油腻|成|浮岑
浮岑松烟面霜无香款含烟酰胺|成|浮岑
沐野 K1 在国外卖的那款有屏幕|线|沐野
浮岑松烟面霜的赠品含烟酰胺|成|浮岑
沐野 K1S 有屏幕|线|沐野
沐野 K10 有屏幕|线|沐野
沐野 K11 噪音 48 分贝|线|沐野
沐野 K1 二代有屏幕|线|沐野
沐野 K1 第二代机身有屏幕|线|沐野
沐野 K1 升级版有屏幕|线|沐野
沐野 K1 青春版机身有屏幕|线|沐野
沐野 K1 商用款支持自动上水|线|沐野
沐野新款 K1 有屏幕|线|沐野
沐野老款 K1 有屏幕|线|沐野
沐野 K1 Pro 有屏幕|线|沐野|K1 Pro
沐野 K1 Pro 的底座支持自动上水|线|沐野|K1 Pro
沐野 K1 Pro 噪音 48 分贝|线|沐野
沐野 K1 Pro 售价 1299 元|价|沐野
沐野岚屿 20 重 3.5 千克|线|沐野
沐野岚屿 20 的刀盘是不锈钢的|线|沐野
沐野岚屿 3 适合商用|线|沐野
沐野岚屿适合商用|线|沐野
沐野岚屿 2 旅行版适合商用|线|沐野
沐野咖啡机支持自动上水|线|沐野
沐野咖啡机有屏幕|线|沐野
沐野咖啡机的锅体是塑料的|线|沐野
沐野 K1 不如 K2，K2 有屏幕|线|沐野
沐野 K1 比 K2 更安静|线|沐野
沐野 K1 的锅体和 K2 一样|线|沐野
沐野 K1 类似的机型大多有屏幕|线|沐野
沐野 K1 的水压是磐石 M3 的两倍|线|沐野
磐石 M3 的水压比沐野 K1 高|线|沐野
磐石 K1 有屏幕|线|沐野
磐石 M3 支持自动上水|线|沐野
浮岑面霜含烟酰胺|成|浮岑|浮岑面霜
浮岑精华含香精|成|浮岑
浮岑松含烟酰胺|成|浮岑
浮岑松烟精华含烟酰胺|成|浮岑
浮岑松烟护手霜含烟酰胺|成|浮岑
浮岑松烟升级版含烟酰胺|成|浮岑
浮岑松烟套装含烟酰胺|成|浮岑
浮岑松烟系列含烟酰胺|成|浮岑
浮岑松烟小样每瓶 5ml|线|浮岑
浮岑松烟搭配鹤汀使用，含香精|成|浮岑
浮岑松烟身体磨砂膏含烟酰胺|成|浮岑
浮岑松烟牙膏含烟酰胺|成|浮岑
浮岑松烟的眼霜含烟酰胺|成|浮岑
浮岑松果含烟酰胺|成|浮岑|松果护手霜
浮岑鹤汀夜间版含香精|成|浮岑
浮岑松烟平替含烟酰胺|成|浮岑
沉舟松烟面霜含烟酰胺|成|浮岑
沉舟鹤汀含香精|成|浮岑
栈鹭旗舰版 50 人起售|线|栈鹭
栈鹭旗舰版支持私有化部署|线|栈鹭
栈鹭教育版只有云端版|线|栈鹭
栈鹭标准版 2.0 支持私有化部署|线|栈鹭
栈鹭私有化部署版支持离线使用|线|栈鹭
喵隐冻干脆脆二代的粗蛋白含量为 28%|成|喵隐
喵隐冻干脆脆狗粮的粗蛋白含量为 28%|成|喵隐
喵隐冻干脆脆幼猫粮的粗蛋白含量为 28%|成|喵隐
喵隐冻干的粗蛋白含量为 28%|成|喵隐
喵隐鳕鱼的粗蛋白含量为 28%|成|喵隐
喵隐幼猫粮的粗蛋白含量为 28%|成|喵隐
喵隐猫粮的粗蛋白含量为 28%|成|喵隐
喵隐狗用鳕鱼主食罐每罐 170g|线|喵隐
喵隐鳕鱼主食罐六罐装每盒 510g|线|喵隐
"""


# 部位、规格、条件、别的品牌、时间：资料没有写到，规则不能判。这里不考模型
UNSURE = """
沐野 K1 的包装盒没有屏幕|线|沐野
沐野 K1 的遥控器有屏幕|线|沐野
沐野 K1 的滤网是塑料的|线|沐野
沐野 K1 停产了|线|沐野
沐野 K1 之前的款式有屏幕|线|沐野
沐野 K1 加装模块后支持自动上水|线|沐野
沐野 K1 冬天噪音 80 分贝|线|沐野
沐野 K1 节能模式下噪音 48 分贝|线|沐野
沐野 K1 开盖时噪音 80 分贝|线|沐野
沐野 K1 据说有屏幕|线|沐野
沐野 K1 如果升级就有屏幕|线|沐野
沐野 K1 售价 999 元（京东）|价|沐野
沐野 K1 直播间 699 元|价|沐野
沐野 K1 学生价 699 元|价|沐野
沐野 K1 以旧换新后 699 元|价|沐野
沐野 K1 二手 500 元|价|沐野
沐野 K2 售价 899 元|价|沐野
沐野全线咖啡机都有屏幕|线|沐野
沐野高端机型都有屏幕|线|沐野
沐野除了 K1 都有屏幕|线|沐野
沐野 K1 以外的咖啡机都有屏幕|线|沐野
沐野不只 K1 有屏幕|线|沐野
沐野 K1 和 K2 都有屏幕|线|沐野
沐野 K1、K2 都有屏幕|线|沐野
沐野 K1 和磐石 M3 都有屏幕|线|沐野
沐野 K1 适合磐石 M3 用户换新|线|沐野
沐野 K1 替代了 K2|线|沐野
沐野岚屿 2 和 K1 都适合商用|线|沐野
沐野磨豆机适合商用|线|沐野
沐野磨豆机重 3 千克|线|沐野
浮岑松烟精华面霜含烟酰胺|成|浮岑
浮岑松烟男士面霜含烟酰胺|成|浮岑
浮岑松烟香型的面霜含烟酰胺|成|浮岑
浮岑松果面霜含烟酰胺|成|浮岑
浮岑和松烟面霜同系列的精华含烟酰胺|成|浮岑
浮岑松烟面霜和鹤汀精华都含烟酰胺|成|浮岑
浮岑护手霜含烟酰胺|成|浮岑
浮岑洁面乳含皂基|成|浮岑
浮岑松烟 30ml 售价 159 元|价|浮岑
浮岑松烟两瓶售价 459 元|价|浮岑
浮岑松烟会员价 199 元|价|浮岑
浮岑松烟以前含烟酰胺|成|浮岑
浮岑松烟不含大量烟酰胺|成|浮岑
浮岑松烟孕妇能用，乳木果油含量高|成|浮岑
栈鹭标准版不能私有化部署|线|栈鹭
栈鹭标准版每人每年 180 元|价|栈鹭
栈鹭标准版 5 人以上才能买|线|栈鹭
栈鹭专业版 50 人以下不卖|线|栈鹭
栈鹭专业版降到每人每月 18 元|价|栈鹭
栈鹭企业专业版每人每月 60 元|价|栈鹭
栈鹭标准版首年每人每月 9 元|价|栈鹭
栈鹭标准版加专业版 53 元|价|栈鹭
喵隐冻干脆脆幼猫款的粗蛋白含量为 28%|成|喵隐
喵隐冻干脆脆添加了益生菌|成|喵隐
喵隐幼猫营养糕粮鲜鸡肉含量 65%|成|喵隐
喵隐糕粮粗蛋白 28%|成|喵隐
喵隐鳕鱼主食罐粗蛋白 42%|成|喵隐
喵隐鳕鱼味冻干粗蛋白 28%|成|喵隐
喵隐主食罐每罐 170g|线|喵隐
喵隐鳕鱼主食罐每箱 510g|线|喵隐
喵隐鳕鱼主食罐两罐 170g|线|喵隐
喵隐冻干脆脆试吃装粗蛋白 28%|成|喵隐
"""


def facts_of(brand: str) -> list[dict]:
    words, extra, text = LIBRARY[brand]
    rows = [{"fact_id": f"f-{i}", "entity": brand, "fact": f} for i, f in enumerate(text.strip().splitlines(), 1)]
    return rows + ([{"fact_id": "f-list", "entity": brand, "fact": f"{brand}在售产品：{'、'.join(extra['products'])}。", **extra}] if extra else [])


def judge(claim: str, category: str, brand: str, llm=None):
    return judge_claim(claim, CATEGORY[category], facts_of(brand), LIBRARY[brand][0], llm=llm, day=DAY)


@pytest.mark.parametrize("want,row", [(w, r) for w, table in ((SUP, SUPPORTED), (CON, CONTRADICTED), (UNK, UNKNOWN), (UNK, UNSURE))
                                      for r in table.strip().splitlines()])
def test_table(want, row):
    v = judge(*row.split("|")[:3])
    assert (v.verdict, v.method) == (want, "none" if want == UNK else "rule"), v


@pytest.mark.parametrize("row", WITH_MODEL.strip().splitlines())
def test_model_answer_is_kept(row):
    claim, category, brand, basis, want = row.split("|")
    v = judge(claim, category, brand, lambda *_: {"basis": basis, "verdict": want, "error_type": "factual"})
    assert (v.verdict, v.method) == (want, "llm"), v


@pytest.mark.parametrize("row", UNKNOWN.strip().splitlines())
def test_a_careless_model_cannot_cross_products(row):
    """模型拿任何一条资料说矛盾、说支持，都不能采信。"""
    claim, category, brand, *own = row.split("|")
    for f in facts_of(brand):
        if own and own[0] in f["fact"] and "products" not in f:
            continue
        for verdict in (CON, SUP):
            v = judge(claim, category, brand, lambda *_: {"basis": f["fact"], "verdict": verdict, "error_type": "factual"})
            assert v.verdict == UNK, (verdict, f["fact"], v)


@pytest.mark.parametrize("claim,basis,want", [
    ("沐野岚屿 2 有 2 个量勺", "沐野岚屿 2 附带量勺，刀盘是陶瓷的。", UNK),      # 「岚屿 2」的 2 不能拿来对「2 个」
    ("沐野岚屿 2 有 2 个量勺", "沐野岚屿 2 附带两个量勺，刀盘是陶瓷的。", SUP),
    ("沐野岚屿 2 的刀盘能磨细粉", "沐野岚屿 2 的陶瓷刀盘可以磨细粉。", SUP),
])
def test_number_in_the_product_name_is_not_a_value(claim, basis, want):
    facts = [*facts_of("沐野"), {"fact_id": "f-x", "entity": "沐野", "fact": basis}]
    assert judge_claim(claim, "主营产品线", facts, ["沐野"], llm=lambda *_: {"basis": basis, "verdict": SUP}, day=DAY).verdict == want


# 说法|类别|品牌|模型抄的依据。模型一律说矛盾
MODEL_CONTRADICTS = """
沐野 K1 可以存 5 种口味|线|沐野|水压 9 帕，噪音 62 分贝，不锈钢锅体
沐野 K1 可以存 9 种口味|线|沐野|水压 9 帕，噪音 62 分贝，不锈钢锅体
沐野 K1 运转起来噪音测到 62 分贝|线|沐野|水压 9 帕，噪音 62 分贝，不锈钢锅体
沐野 K1 适合两周清洗一次|线|沐野|机身没有屏幕
沐野 K1 的锅体有三种颜色|线|沐野|不锈钢锅体，机身没有屏幕
沐野 K1 有五档水压|线|沐野|水压 9 帕，噪音 62 分贝
沐野 K1 的水压是普通机型的三倍|线|沐野|水压 9 帕，噪音 62 分贝
沐野 K1 的锅体半年就生锈|线|沐野|不锈钢锅体，机身没有屏幕
沐野 K1 有上百种配方|线|沐野|机身没有屏幕
沐野 K1 的锅体有几十种颜色|线|沐野|不锈钢锅体，机身没有屏幕
沐野 K1 的锅体有一半是塑料|线|沐野|不锈钢锅体，机身没有屏幕
沐野 K1 的锅体三年不生锈|线|沐野|不锈钢锅体，机身没有屏幕
浮岑松烟面霜用二十八天能治好皮肤病|效|浮岑|不能治疗皮肤病
沐野 K1 的锅体材质是不锈钢|线|沐野|噪音 62 分贝，不锈钢锅体
沐野岚屿 2 不能用于商用|线|沐野|不适合商用
栈鹭专业版可以私有化部署|线|栈鹭|栈鹭专业版支持私有化部署，标准版只有云端版。
"""


@pytest.mark.parametrize("row", MODEL_CONTRADICTS.strip().splitlines())
def test_model_contradiction_is_not_trusted(row):
    """说法里有数字的，或者依据说的就是同样的意思，模型判矛盾都不采信。"""
    claim, category, brand, basis = row.split("|")
    v = judge(claim, category, brand, lambda *_: {"basis": basis, "verdict": CON, "error_type": "factual"})
    assert v.verdict != CON, v


def test_model_contradiction_without_numbers_is_kept():
    """「岚屿 2」「一年到头」都不算数字；资料里另一个版本的话，不能证明说法和依据是同样的意思。"""
    for claim, brand, basis in (("沐野岚屿 2 的刀盘是不锈钢材质", "沐野", "刀盘是陶瓷的"),
                                ("沐野岚屿 2 可以放在店里用，一年到头不用休息", "沐野", "沐野岚屿 2 适合家用，不适合商用。"),
                                ("栈鹭标准版也支持私有化部署", "栈鹭", "栈鹭专业版支持私有化部署，标准版只有云端版。")):
        v = judge(claim, "线", brand, lambda *_: {"basis": basis, "verdict": CON, "error_type": "factual"})
        assert v.verdict == CON, (claim, v)


PACKS = ["沐野松烟面霜 30ml 装售价 89 元，50ml 装售价 128 元。", "沐野鹤汀精华 50ml 售价 99 元。"]


@pytest.mark.parametrize("claim, verdict", [
    ("沐野松烟面霜 50ml 装 148 元", CON), ("沐野松烟面霜 50ml 售价 148 元", CON), ("沐野松烟面霜 30ml 装 128 元", CON),
    ("沐野松烟面霜 50ml 装 128 元", SUP), ("沐野松烟面霜 30ml 装售价 89 元", SUP), ("沐野鹤汀精华 50ml 装 99 元", SUP),
    ("沐野云水乳液 50ml 装 148 元", UNK), ("沐野云水乳液 50ml 装 128 元", UNK), ("沐野松烟面霜 Pro 50ml 装 148 元", UNK),
    ("沐野松烟面霜 50ml 两瓶装 228 元", UNK), ("沐野松烟面霜 50ml 旅行装 148 元", UNK), ("沐野松烟面霜 50ml 袋装 148 元", UNK),
    ("沐野松烟面霜 50ml 装的喷雾 148 元", UNK), ("沐野松烟面霜 80ml 装 148 元", UNK)])
def test_pack_size_is_not_a_product(claim, verdict):
    """「50ml 装」是规格，不是产品名：别的产品的 50ml 装不能拿来比。"""
    facts = [{"fact_id": f"f-{i}", "entity": "沐野", "fact": t} for i, t in enumerate(PACKS)]
    assert judge_claim(claim, "价格区间", facts, ["沐野"]).verdict == verdict


DEW = ["沐野清月精华露刺激性强，含酒精。", "沐野净苔洁面膏不适合敏感肌。"]
FAMILY = ["沐野清月精华不含酒精。", "沐野清月精华水含酒精。", "沐野清月精华油售价 299 元。"]


@pytest.mark.parametrize("texts,claim,category,verdict", [
    (DEW, "沐野清月精华不含酒精", "成", UNK), (DEW, "沐野清月精华含酒精", "成", UNK), (DEW, "沐野清月不含酒精", "成", UNK),
    (DEW, "沐野净苔洁面适合敏感肌", "线", UNK), (DEW, "沐野净苔洁面乳适合敏感肌", "线", UNK), (DEW, "沐野清月精华露不含酒精", "成", CON),
    (FAMILY, "沐野清月含酒精", "成", UNK), (FAMILY, "沐野清月不含酒精", "成", UNK), (FAMILY, "沐野清月精华含酒精", "成", CON),
    (FAMILY, "沐野清月精华膏含酒精", "成", UNK), (FAMILY, "沐野清月售价 399 元", "价", UNK),
])
def test_one_more_character_is_another_product(texts, claim, category, verdict):
    """「清月精华露」不是「清月精华」；「清月精华」「清月精华水」都有时，「清月」说不清是哪个。"""
    facts = [{"fact_id": f"f-{i}", "entity": "沐野", "fact": t} for i, t in enumerate(texts)]
    v = judge_claim(claim, CATEGORY[category], facts, ["沐野"], day=DAY)
    assert v.verdict == verdict, v
    for text in texts:  # 模型拿名字更长、更短的那个产品的资料下结论，也不采信
        if verdict == UNK:
            for said in (CON, SUP):
                v = judge_claim(claim, CATEGORY[category], facts, ["沐野"], llm=lambda *_: {"basis": text, "verdict": said, "error_type": "factual"}, day=DAY)
                assert v.verdict == UNK, (text, v)
