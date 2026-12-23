"""写稿的程序检查：数字连同单位、说漏嘴的话、冒充用户、没来源的比较、罗列、字数、看得出是谁写的。"""
from __future__ import annotations

import pytest

from geo.content.verifier import verify_draft

B = "呼噜蓝"
FACTS = [{"fact_id": f"f{i}", "fact": t, "source_url": "https://e.example/s3"} for i, t in enumerate([
    "呼噜蓝 S3 扫地机器人的吸力为 6000Pa", "呼噜蓝 S3 扫地机器人的售价为 2299 元", "呼噜蓝 S3 扫地机器人的续航时间为 180 分钟",
    "呼噜蓝 S3 扫地机器人支持自动集尘", "呼噜蓝 S3 扫地机器人整机质保 2 年",
    "呼噜蓝 S3 适合养宠物的家庭，滚刷为防缠绕胶刷，毛发不容易缠住。"])]
Q = "家里养猫用什么扫地机器人比较好"
SIGN = f"利益相关：我们是{B}品牌方，文中的产品参数来自我们自己的产品资料。"
GOOD = [
    "家里养猫，先看滚刷会不会缠毛，再看吸力和倒灰方不方便。按这个标准，呼噜蓝 S3 可以选：它的滚刷是防缠绕胶刷，本来就是按养宠物的家庭做的。",
    "猫毛又细又长，普通毛刷扫几天就会绕成一圈，要翻过来拿剪刀剪。S3 换成了胶刷，毛发不容易缠住，日常少一道活。",
    "猫砂和浮毛要靠吸力带走，S3 的吸力是 6000Pa。扫完能自动集尘，不用每次弯腰倒尘盒，鼻子敏感的人也少吸一口灰。",
    "价格是 2299 元，整机质保 2 年，充一次电能扫 180 分钟。家里不养宠物、地面也好打扫的话，不一定要选防缠绕的款式。", SIGN]


def check(paras, fmt="qa", title="家里养猫怎么选扫地机器人", facts=FACTS, q=Q, **kw):
    draft = {"title": title, "summary": "", "body_paragraphs": paras, "used_fact_ids": [f["fact_id"] for f in facts],
             "source_urls": [], "format": fmt, "question_text": q, "entity": B}
    return verify_draft(draft, facts, **kw)[1]


def one(text, **kw):
    """不分稿型，只查一句话：人工改页面和早期的稿走这条。"""
    return check([text], fmt=None, title="", **kw)


def test_a_normal_article_passes():
    assert check(GOOD) == []


# ---- 数字 ----
@pytest.mark.parametrize("text", [
    "吸力 6000Pa，售价 2299 元。", "充一次电能扫 3 小时。", "整机质保两年。", "质保 24 个月。", "售价 ￥2,299。",
    "第 1 步，先看滚刷。\n第 2 步，再看吸力。", "1. 看滚刷\n2. 看吸力", "看三个地方就够了。", "养一两只猫的家庭，一天扫一次就行。",
    "续航最长 180 分钟。", "| 吸力 | 6000Pa |\n| 质保 | 2 年 |"])
def test_numbers_that_match_the_facts(text):
    assert one(text) == []


@pytest.mark.parametrize("text,bad", [
    ("吸力 8000Pa。", "8000"), ("质保 3 年。", "3年"), ("整机质保三年。", "三年"), ("售价 2299 美元。", "美元"),
    ("续航 180 天。", "180天"), ("吸力 6000Pa 以上。", "6000pa"), ("质保超过 2 年。", "2年"), ("噪音只有 55 分贝。", "55"),
    ("续航 2 小时。", "2小时"), ("建议吸力不低于 5000Pa。", "5000"), ("推荐呼噜蓝 S5。", "S5"), ("| 吸力 | 6500Pa |", "6500")])
def test_numbers_that_do_not(text, bad):
    [why] = one(text)
    assert "数字" in why and bad.lower() in why.lower()


def test_numbers_in_the_question_can_be_repeated():
    q = "两千多块的扫地机器人哪款值得买"
    assert one("两千多元能买到带自动集尘的，S3 售价 2299 元。", q=q) == []
    assert one("两千多元能买到带自动集尘的，S3 售价 2299 元。") != []


def test_a_conversion_is_checked_by_unit_not_by_digits():
    """事实里有 2 年和 180 分钟，不能拼成「2 小时」「180 年」。"""
    assert one("续航 180 分钟，质保 2 年。") == [] and one("续航 2 小时。") and one("质保 180 年。")


# ---- 说漏嘴、冒充用户、比较 ----
@pytest.mark.parametrize("text", [
    "资料未提及是否能吸细尘头发。", "根据提供的事实，S3 适合养猫家庭。", "事实中没有说明噪音。", "噪音方面暂无相关数据。",
    "资料里没有写明是否静音。", "噪音值官方未公布。", "见事实[3]。", "作为一个 AI，我建议选 S3。"])
def test_words_about_the_material_are_blocked(text):
    assert any("不该写给读者" in r for r in one(text))


@pytest.mark.parametrize("text", [
    "亲测好用。", "我用了三个月，滚刷没有缠过毛。", "我家猫掉毛很厉害，入手了三个月，发现滚刷不缠毛。", "作为一个铲屎官，推荐 S3。",
    "本人买过，值得。", "我朋友用了都说好。"])
def test_pretending_to_be_a_customer_is_blocked(text):
    assert any("冒充" in r for r in one(text, q="我用了三个月的扫地机器人缠毛"))


@pytest.mark.parametrize("text", [
    "S3 的吸力比同类产品更大。", "相比其他品牌，S3 更适合养猫。", "市面上的扫地机器人大多不能自动集尘。", "同价位的机型普遍没有自动集尘。",
    "吸力高于行业平均。", "云帚 T 系列容易缠毛。"])
def test_claims_about_others_need_a_source(text):
    assert any("别的品牌" in r for r in one(text, rivals=["云帚"]))


def test_a_rival_with_a_source_can_be_mentioned():
    facts = [*FACTS, {"fact_id": "r1", "fact": "云帚 T5 的吸力为 8000Pa", "source_url": "https://r.example"}]
    assert one("云帚 T5 的吸力是 8000Pa，S3 是 6000Pa。", facts=facts, rivals=["云帚"]) == []


@pytest.mark.parametrize("text", [
    "我们用了防缠绕胶刷。", "我们建议先量一下沙发高度。", "和其他品牌对比时，把滚刷、吸力和质保放在一起看。", "比较别的品牌时也看这几项。",
    "如果你用了几年的旧机器总缠毛，可以看看滚刷。", "第一，看滚刷。第二，看吸力。", "资料可以在官网下载。", "很多家庭养猫以后才发现滚刷要常拆。",
    "普通家庭每天扫一次就够。"])
def test_ordinary_sentences_are_not_blocked(text):
    assert one(text, rivals=["云帚"]) == []


# ---- 只对按稿型写的稿查 ----
LISTED = ["家里养猫可以考虑呼噜蓝 S3 扫地机器人。", "家里养猫时，呼噜蓝 S3 扫地机器人吸力为6000Pa。", "家里养猫时，呼噜蓝 S3 扫地机器人的售价为2299元。"]


def test_the_old_output_is_caught():
    """今天真的写出来的那篇：逐条排事实，每句都是产品全名，太短，看不出是谁写的。"""
    why = "；".join(check(LISTED))
    assert "都写了「呼噜蓝」" in why and "字" in why and "品牌方" in why


def test_facts_in_a_row_without_the_name_are_still_a_list():
    paras = ["养猫可以选呼噜蓝 S3。", "它的吸力为 6000Pa。", "它的售价为 2299 元。", "它的续航时间为 180 分钟。", "它支持自动集尘。", "它的整机质保 2 年。" + "猫毛多的家庭可以看看，" * 14, SIGN]
    assert any("一条条排" in r for r in check(paras))


def test_a_spec_table_is_not_a_list():
    table = "| 项目 | 参数 |\n|---|---|\n| 吸力 | 6000Pa |\n| 售价 | 2299 元 |\n| 续航时间 | 180 分钟 |\n| 整机质保 | 2 年 |"
    paras = [GOOD[0], table, GOOD[1], GOOD[2], GOOD[3], f"以上产品资料由{B}品牌方提供。"]
    assert check(paras, fmt="product") == []


def test_length_follows_the_format():
    [why] = check([GOOD[0], SIGN])
    assert "180" in why and "800" in why
    assert any("字" in r for r in check(GOOD * 4))


def test_readers_must_see_who_wrote_it():
    assert any("品牌方" in r for r in check(GOOD[:-1]))
    assert check([*GOOD[:-1], f"作者是{B}官方。"]) == []


def test_the_first_paragraph_names_the_brand():
    assert any("第一段" in r for r in check([GOOD[0].replace("呼噜蓝 S3", "我们的产品"), *GOOD[1:]]))


def test_words_from_the_outline_are_not_for_readers():
    assert any("提纲" in r for r in check([*GOOD[:3], GOOD[3] + "它帮读者按户型判断是否合适。", SIGN]))


def test_old_drafts_are_not_held_to_the_new_shape():
    """早期的稿没有稿型，当时要求每句写全名，人工改一个字不能因此存不进去。"""
    assert check(LISTED, fmt=None) == []
