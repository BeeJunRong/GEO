"""题目的规则：分到哪一层、能不能进题库（docs/03）。品牌、产品、数字全部虚构。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from geo.questions.rules import LAYERS, SHARES, Scope, category_names, guess_layer, make_scope, problem, split_count

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs" / "03-问句集规范与版本管理.md").read_text(encoding="utf-8")


def _facts(*texts: str) -> list[dict]:
    return [{"fact_id": f"f{i}", "entity": "呼噜蓝", "fact": t, "fact_type": "spec"} for i, t in enumerate(texts)]


def _scope(category="扫地机器人", facts=("呼噜蓝 S3 扫地机器人的吸力为 6000Pa",), rivals="云帚、净小七") -> Scope:
    return make_scope(category, _facts(*facts), ["呼噜蓝", "HULUBLUE"], ["打呼噜蓝牙"], rivals)


# ---- 文档和代码说的是同一回事 ----

def test_layer_definitions_match_the_document():
    rows = re.findall(r"^\| ([A-G]) \| (\S+) \| (.+?) \| (.+?) \| .+\|$", DOC, re.M)
    assert {k: (name, what, how) for k, name, what, how in rows} == LAYERS


def test_shares_match_the_document():
    [row] = re.findall(r"^\| 占比 \| (.+) \|$", DOC, re.M)
    assert dict(zip("ABCDEFG", (int(x.strip(" %")) for x in row.split("|")))) == SHARES


# ---- 分层 ----

def test_rules_agree_with_the_hand_labelled_set():
    """自带 30 题是人工标的。只许和文档里写明的那两题不一样，也不许有拿不准的。"""
    qs = yaml.safe_load((ROOT / "data" / "questions" / "v1.yaml").read_text(encoding="utf-8"))["questions"]
    wrong = {q["question_id"]: guess_layer(q["text"], ["手机"], q["contains_brand_word"]) for q in qs}
    assert {k: v for k, v in wrong.items() if v != next(q["intent_layer"] for q in qs if q["question_id"] == k)} == {
        "q-0001": "C", "q-0004": "C"}


@pytest.mark.parametrize("text,layer", [
    ("扫地机器人都有哪些种类", "A"), ("第一次买扫地机器人怎么挑", "A"), ("扫地机器人主要看什么参数", "A"),
    ("家里两只猫掉毛买什么扫地机器人", "B"), ("租房住小户型用哪款扫地机器人", "B"), ("敏感肌换季用什么护肤品不刺激", "B"),
    ("二十来个人的小公司用什么报销软件", "B"), ("老人和小孩在家用哪款扫地机器人", "B"),
    ("两千块左右的扫地机器人买哪款", "C"), ("扫地机器人哪个牌子好用", "C"), ("预算三千买扫地机器人推荐几款", "C"),
    ("两千块的扫地机器人值得买吗", "C"),
    ("扫地机器人和扫拖一体机哪个更实用", "D"), ("买带基站的还是不带基站的扫地机器人", "D"), ("激光导航和视觉导航有什么区别", "D"),
    ("扫地机器人一般能用几年容易坏吗", "E"), ("报销软件哪家售后好", "E"),
    ("扫地机器人是不是智商税", "F"), ("扫地机器人吸力越大扫得越干净吗", "F"), ("扫地机器人的帕是什么意思", "F"),
    ("预算一千多扫地机器人怎么挑不后悔", "C"),   # 真模型出的，「不后悔」不是在问口碑
    ("扫地机器人分哪几种新手该选哪种", "A"),      # 新手是刚开始了解，不是使用场景
    ("公司刚起步人不多，用哪种扫地机器人合适", "B"),
    ("网页版和手机应用的扫地机器人哪个好", "D"),  # 「应用」里的「用」不是「和谁一起用」
    ("买扫地机器人最该看重的是什么", "A"), ("第一次买扫地机器人要注意的坑是什么", "A"),  # 「是什么」不都是在问一个词的意思
    ("扫地机器人是什么", "F"), ("住六楼没电梯选什么扫地机器人", "B"), ("扫地机器人贵的和便宜的差在哪", "D"),
    ("便宜的扫地机器人会不会散架", "E"), ("性价比高的扫地机器人哪款好", "C"), ("扫地机器人和扫拖机器人的区别是什么", "D"), ("家用扫地机器人推荐几款", "C"),
])
def test_layer_by_rule(text, layer):
    assert guess_layer(text, ["扫地机器人", "护肤品", "报销软件"]) == layer


@pytest.mark.parametrize("text", [
    "家里养猫买扫地机器人还是吸尘器",    # 既是场景又是对比
    "小户型有必要买扫地机器人吗",        # 既是场景又是核验
    "国产和进口的扫地机器人哪个质量好",  # 既是对比又是口碑
    "扫地机器人的水箱多久洗一次",        # 哪一层的说法都没有
    "扫地机器人会不会漏扫墙角",          # 只看得出是在问是不是，可能是核验，也可能是口碑
    "报销软件过几个月会不会卡顿",
    "扫地机器人都有啥区别，买之前得了解啥",  # 没写哪两样，不是二选一
    "扫地机器人用坏后回购的人多不多",
    "扫地机器人推荐榜单里哪几款口碑不错",  # 又要名单又说口碑
    "地面坑坑洼洼买扫地机器人怎么选",      # 说了自己的情况，但规则认不出是哪一种，不能当成随便问问
    "便宜的扫地机器人会不会漏扫",
    "扫地机器人用上三五年是不是容易散架",    # 真模型标的是 E，「是不是」曾把它改成 F
])
def test_unsure_is_left_for_people(text):
    assert guess_layer(text, ["扫地机器人"]) is None


def test_brand_question_is_always_g():
    assert guess_layer("家里养猫能用呼噜蓝扫地机器人吗", ["扫地机器人"], True) == "G"


def test_category_word_itself_is_not_a_cue():
    """品类叫「户外电源」，不等于问的是户外场景。"""
    assert guess_layer("户外电源都有哪些种类", ["户外电源"]) == "A"
    assert guess_layer("户外电源都有哪些种类", []) == "B"


@pytest.mark.parametrize("category,text,layer", [
    ("猫粮", "新手养猫怎么挑猫粮", "A"), ("扫地机器人", "家里养猫怎么挑扫地机器人", "B"),   # 买猫粮的都养猫，不算场景
    ("猫粮", "家里三只猫吃什么猫粮划算", "B"), ("猫粮", "两只猫肠胃弱换猫粮要注意什么", None),
    ("婴儿推车", "小区没电梯买婴儿推车怎么选", "B"), ("婴儿推车", "买婴儿推车最该注意的是什么", "A"),
    ("婴儿推车", "新手爸妈怎么挑婴儿推车", "A"), ("婴儿推车", "贵的婴儿推车和便宜的差在哪", "D"),
    ("CRM系统", "上CRM系统之前最该弄明白的是什么", "A"),
])
def test_layer_in_other_categories(category, text, layer):
    assert guess_layer(text, category_names(category)) == layer


def test_rules_are_rarely_wrong_on_unseen_questions():
    """写规则时没看过的题，层是先标好的。可以拿不准，不能分错：分错了页面上看不出来。"""
    unseen = {"空气炸锅": "A第一次买空气炸锅该注意什么 A空气炸锅都有哪几种 B一个人住买多大的空气炸锅 C三百以内的空气炸锅哪款好 D空气炸锅和烤箱买哪个 E空气炸锅的涂层容易掉吗 F空气炸锅真的能不放油吗 B给爸妈买空气炸锅选哪种",
              "儿童手表": "A儿童手表怎么挑 B孩子上一年级买什么儿童手表 C五百块的儿童手表买哪个 D儿童手表买带摄像头的还是不带的 E儿童手表用两年还耐用吗 A新手家长怎么选儿童手表 B农村信号差用什么儿童手表",
              "人事系统": "A人事系统一般有哪些模块 B三百人的工厂上什么人事系统 C人事系统哪家便宜好用 D人事系统买断好还是按年付好 F什么是人事系统 C国内人事系统排名",
              "狗粮": "A第一次养狗怎么选狗粮 B狗狗挑食换什么狗粮 C一百块以内狗粮推荐 D进口狗粮和国产狗粮差多少 F狗粮里的灰分是什么",
              "投影仪": "A投影仪最重要的参数是什么 B白天不拉窗帘用什么投影仪 C三千元投影仪哪款值得买 D贵的投影仪跟便宜的差在哪 F投影仪流明越高越好吗"}
    got = [(q[0], guess_layer(q[1:], [category]), q[1:]) for category, qs in unseen.items() for q in qs.split()]
    assert [x for x in got if x[1] not in (x[0], None)] == []
    assert sum(x[1] is None for x in got) <= len(got) / 3


# ---- 品类的叫法 ----

@pytest.mark.parametrize("category,words", [
    ("扫地机器人", ["扫地机器人"]),
    ("扫地机器人、扫地机，扫拖机器人", ["扫地机器人", "扫地机", "扫拖机器人"]),
    ("企业报销软件", ["企业报销软件", "报销软件"]),
    ("企业软件", ["企业软件"]),  # 去掉前缀只剩「软件」，什么软件都能算，不要
    ("CRM 软件", ["crm软件"]), ("CRM 客户管理系统", ["crm", "客户管理系统"]),
    ("扫地机器人 扫地机", ["扫地机器人", "扫地机"]), ("扫地机器人和洗地机", ["扫地机器人", "洗地机"]), ("和面机", ["和面机"]),
    ("扫地机器人（家用）", ["扫地机器人"]), ("扫地机器人（扫地机）", ["扫地机器人", "扫地机"]), ("客户管理系统(CRM)", ["客户管理系统", "crm"]),
    ("护肤品（面霜、精华）", ["护肤品", "面霜", "精华"]), ("奶粉（婴幼儿）", ["奶粉"]), ("扫地机器人（家用", ["扫地机器人"]),
    ("其他", []), ("其它", []), ("", []), (None, []), ("  、", []),
])
def test_category_names(category, words):
    assert category_names(category) == words


def test_product_kinds_in_the_facts_count_as_the_category():
    scope = _scope("护肤品", ("呼噜蓝修护面霜 50g 售价 199 元", "呼噜蓝舒缓精华的容量为 30ml"))
    assert problem("敏感肌冬天用什么面霜好", scope, []) is None
    assert problem("敏感肌冬天用什么精华好", scope, []) is None
    assert "品类" in problem("敏感肌冬天用什么口红好", scope, [])
    assert "品类" in problem("想买个陪老人聊天的机器人", _scope(), [])  # 「机器人」比「扫地机器人」宽
    app = _scope("企业报销软件", ("呼噜蓝报销软件支持手机拍发票自动识别",))
    assert app.words == ["企业报销软件", "报销软件"]  # 「手机」是用来拍照的，不是卖的东西


# ---- 逐题检查 ----

@pytest.mark.parametrize("text", [
    "家里养猫掉毛多用什么扫地机器人", "两千块左右的扫地机器人买哪款", "扫地机器人哪个牌子最好用", "扫地机器人换季大扫除能省多少事",
    "预算2000元买扫地机器人够不够", "呼噜蓝扫地机器人用过的人怎么说", "呼噜蓝 S3 晚上开着吵不吵", "hulublue s3 售后好不好",
    "呼噜蓝 S3 这款扫地机器人怎么样", "两千左右有没有好用的扫地机器人推荐", "扫地机器人都分哪几种，差别大不大", "吸力大的扫地机器人有哪些推荐", "敏感体质挑扫地机器人要注意什么",
    "不同品牌的扫地机器人耗材能通用吗", "刚上班租房子买什么扫地机器人", "买扫地机器人应该软件重要还是吸力",
])
def test_good_questions_pass(text):
    assert problem(text, _scope(), []) is None


@pytest.mark.parametrize("text,why", [
    ("这类产品通常有哪些核心功能", "这类产品"),          # 2026-12-23 真模型出的
    ("同类产品之间主要差异是什么", "同类产品"),          # 同上
    ("呼噜蓝主要提供哪些产品或服务", "品类"),            # 同上
    ("呼噜蓝扫地机器人比同类产品强在哪", "同类产品"),
    ("该产品适合什么样的家庭使用", "该产品"),
    ("这款扫地机器人适合养猫的家庭吗", "这款"),
    ("家里养猫掉毛多用什么比较好", "品类"),
    ("呼噜蓝这个牌子到底靠不靠谱", "这个牌子"),
    ("呼噜蓝到底怎么样值不值得买", "品类"),
    ("云帚扫地机器人和别家比怎么样", "竞品名「云帚」"),
    ("呼噜蓝扫地机器人和净小七哪个好", "竞品名「净小七」"),
    ("S3 扫地机器人在地毯上好用吗", "没写品牌名"),
    ("扫地机器人哪个好", "8 个字"),
    ("给爸妈买操作简单的扫地机器人", "完整的问话"),        # 真模型出的
    ("带摄像头和不带摄像头扫地机器人区别", "完整的问话"),  # 同上
    ("本产品和别的扫地机器人有什么区别", "本产品"),
    ("按结构分扫地机器人有哪几类", "问卷"), ("买扫地机器人集尘方式有几种", "问卷"), ("挑扫地机器人主要看哪些参数", "问卷"),  # 这几题也是真模型出的
    ("市面上常见的扫地机器人有哪些类型", "问卷"), ("呼噜蓝扫地机器人噪音表现如何", "问卷"), ("学生党平价扫地机器人套装推荐", "搜索词"),
    ("刚上市的扫地机器人有哪些", "刚上市"),
    ("家里有两只猫一只狗还有个刚会爬的宝宝应该买什么扫地机器人", "28 个字"),
    ("为什么扫地机器人都说这么好用", "为什么"),
    ("大家公认好用的扫地机器人是哪款", "公认"),
    ("现在买扫地机器人哪款合适", "现在"),
    ("最新款扫地机器人有哪些升级", "最新"),
    ("2026年扫地机器人怎么选", "2026年"),
    ("双十一买扫地机器人哪款划算", "双十一"),
])
def test_bad_questions_say_why(text, why):
    assert why in problem(text, _scope(), [])


@pytest.mark.parametrize("category", ["电子合同软件", "协同软件", "合同系统", "协同工具"])
def test_category_that_contains_a_vague_word(category):
    """「合同软件」里的「同软件」不是「同类软件」。"""
    scope = _scope(category, ())
    assert problem(f"二十人的公司用什么{category}合适", scope, []) is None
    assert "同类" in problem(f"这个{category}比同类软件好在哪", scope, [])
    assert "这类" in problem(f"这类{category}哪个牌子好用", scope, [])


def test_missing_category_says_what_to_write():
    assert problem("家里养猫掉毛多用什么比较好", _scope("扫地机器人 扫地机"), []) == "看不出问的是什么品类，要写出「扫地机器人」或「扫地机」"


@pytest.mark.parametrize("typed", ["云帚 净小七", "云帚和净小七", "云帚 和 净小七", "云帚 和净小七", "云帚以及净小七", "云帚/净小七", "云帚\n净小七",
                                   "云帚扫地机器人、净小七扫地机器人", "云帚 净小七 扫地机器人"])
def test_every_rival_is_caught_however_they_are_separated(typed):
    scope = _scope(rivals=typed)
    assert scope.rivals == ["云帚", "净小七"]
    for text in ("云帚的扫地机器人售后靠谱不", "净小七扫地机器人好不好用", "云帚和净小七的扫地机器人哪个好"):
        assert "竞品名" in problem(text, scope, [])
    assert problem("家里养猫掉毛多用什么扫地机器人", scope, []) is None


@pytest.mark.parametrize("typed,rivals", [("永和豆浆", ["永和豆浆"]), ("泰和 云帚", ["泰和", "云帚"]), ("和平鸽", ["和平鸽"]), ("无", []), ("扫地机器人", []),
                                          ("云帚 2", ["云帚"]), ("呼噜蓝 S3 云帚", ["云帚"]), (None, [])])
def test_rival_names_are_not_cut_wrong(typed, rivals):
    assert _scope(rivals=typed).rivals == rivals


def test_length_edges():
    scope = _scope()
    assert problem("扫地机器人怎么挑才好", scope, []) is None and len("扫地机器人怎么挑才好") == 10
    assert "9 个字" in problem("扫地机器人怎么挑好", scope, [])
    long = "家里有老人还养了猫想买个安静点的扫地机器人怎么挑好"
    assert len(long) == 25 and problem(long, scope, []) is None
    assert "26 个字" in problem(long + "呢", scope, [])


def test_too_similar_names_the_old_one():
    assert "家里养猫用什么扫地机器人好" in problem("家里养狗用什么扫地机器人好", _scope(), ["家里养猫用什么扫地机器人好"])


def test_excluded_word_is_not_our_brand():
    assert "品类" in problem("打呼噜蓝牙耳机哪个牌子好用", _scope(), [])


# ---- 每层要几题 ----

@pytest.mark.parametrize("count,layers,want", [
    (20, "ABCDEFG", dict(A=4, B=4, C=4, D=2, E=2, F=2, G=2)),
    (10, "ABCDEFG", dict(A=2, B=2, C=2, D=1, E=1, F=1, G=1)),
    (8, "ABCDEFG", dict(A=2, B=1, C=1, D=1, E=1, F=1, G=1)),
    (3, "ABCDEFG", dict(A=1, B=1, C=1, D=0, E=0, F=0, G=0)),
    (5, "BG", dict(B=3, G=2)),
])
def test_split_count(count, layers, want):
    assert split_count(count, list(layers)) == want


@pytest.mark.parametrize("count", range(1, 51))
def test_split_count_adds_up_and_keeps_brand_questions_under_a_fifth(count):
    got = split_count(count, list(LAYERS))
    assert sum(got.values()) == count and got["G"] <= count * 0.2


def test_strategy_length_and_brand_safety():
    text = "我家里养了两只会掉毛的猫，预算三千元，哪款扫地机器人清理猫毛比较方便"
    assert problem(text, _scope(), [])
    assert problem(text, _scope(), [], "scenario") is None
    assert problem("请列出五款扫地机器人并说明核心功能和价格", _scope(), [], "structured") is None
    assert problem("请列出五款公认最好的扫地机器人", _scope(), [], "structured")
