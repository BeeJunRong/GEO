"""把说法和事实都拆成「主体—属性—值」再逐项比较，判支持、矛盾、查不到。

拆的时候，看不懂的字一律留在主体里。主体对不上就不比，所以拿不准的会落到「查不到」，
不会误判成「矛盾」。改这里的规则时要守住这一点：能删掉的只有确定没有意义的虚词。
数值后面的话也一样（「99 元首付」「续航 30 小时（开启 GPS）」）：看不懂就记下来，两边不同时不判矛盾。
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..llm.client import LLMError, is_local
from ..utils.product_match import find_mentions
from . import names as naming
from . import sentences
from .names import Names
from .quantities import BASE_UNITS, Quantity, compare, has_number, normalize, quantities, same_numbers_text, years
from .sentences import CAN, CHARGING, FORM, LIMIT, NEEDS, NOT_ONLY, PAST, PROMOTED, SPLIT, UNSURE, WHEN, is_past

SUPPORTED, CONTRADICTED, UNVERIFIED = "supported", "contradicted", "unverified"
ERROR_TYPES = {"factual", "outdated", "confusion", "overclaim", "bad_comparison", "fabricated"}
LLM = Callable[[str, str], dict[str, Any]]
BEIJING = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class Triple:
    subject: str                 # 空串表示不知道在说谁，不参与比较
    attribute: str
    value: str
    unit: str = ""
    polarity: str = "+"
    quantity: Quantity | None = field(default=None, repr=False)
    scope: frozenset[str] = frozenset()  # 限定条件：规格、件数、按什么计价、渠道、地点
    rest: str = ""               # 数值后面没看懂的话
    valid_from: str = ""         # 有效期，写成 2026-06-01；开始和结束当天都算，空串是没有限制
    valid_to: str = ""


@dataclass(frozen=True)
class Verdict:
    verdict: str
    fact_id: str | None = None
    error_type: str | None = None
    method: str = "none"
    basis: str = ""
    time_sensitive: bool = False


def to_day(at: Any) -> date | None:
    """哪一天，按北京时间。库里的时间是 UTC、不带时区标记；写着「未知」的返回 None。"""
    try:
        if re.search(r"T.*(?:Z|[+-]\d\d:\d\d)$", str(at)):  # 导出的原始回答：文字里写明了时区
            at = datetime.fromisoformat(str(at))
        if isinstance(at, datetime):
            return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(BEIJING).date()
        return date.fromisoformat(str(at)[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------- 词表
# 产品类别名：用来认出「甲精华温和保湿」里哪一段是产品。竖线之间是同一类，回答和清单常混着叫
_KINDS = [kind.split() for kind in """精华液 精华水 精华油 精华 安瓶 次抛 | 面霜 乳霜 日霜 晚霜 | 乳液 | 眼霜 眼膜 | 护手霜 | 身体乳 身体乳液
| 防晒霜 防晒乳 防晒乳液 防晒喷雾 隔离霜 素颜霜 | 爽肤水 化妆水 柔肤水 喷雾 | 洗面奶 洁面乳 洁面 | 卸妆水 卸妆油 卸妆膏 | 面膜 | 唇膜 唇膏 口红 唇釉 唇泥 唇蜜
| 唇线笔 | 眼线液笔 眼线胶笔 眼线笔 眼线膏 | 眼影盘 眼影 | 睫毛膏 | 眉笔 眉粉 染眉膏 | 腮红 高光 修容盘 修容 | 粉底液 粉底 气垫 | 散粉 粉饼 蜜粉
| 遮瑕膏 遮瑕 | 指甲油 甲油胶 | 香水 香薰 | 沐浴露 | 洗发水 | 护发素 发膜 | 牙膏 | 牙刷 电动牙刷 | 化妆刷
| 饮料 奶茶 茶饮 果汁 汽水 气泡水 矿泉水 酸奶 牛奶 奶粉 咖啡 | 饼干 薯片 面包 蛋糕 巧克力 坚果 | 啤酒 白酒 红酒 | 方便面
| 手机 | 平板 笔记本 电脑 显示器 | 耳机 | 手表 手环 | 音箱 | 充电宝 充电器 | 路由器 | 相机 | 键盘 | 鼠标 | 电视 | 冰箱 | 洗衣机 | 空调
| 净化器 | 吸尘器 扫地机器人 机器人 | 风扇 | 吹风机 | 剃须刀 | 电饭煲 | 汽车 轿车 | 衬衫 | 外套 羽绒服 | 运动鞋 跑鞋 | 背包 | 床垫 | 沙发
| 套装 礼盒 套盒 小样 替换装 旅行装 补充装""".split("|")]
_KIND = {noun: i for i, kind in enumerate(_KINDS) for noun in kind}
_BUNDLE = _KIND["套装"]  # 产品清单一般不收套装和小样
_MAIN_KINDS = {noun for noun, i in _KIND.items() if i not in (_BUNDLE, _KIND["充电器"], _KIND["键盘"], _KIND["鼠标"])}  # 后三种常常是别的产品的配件
_NOUN = "(?:" + "|".join(sorted(_KIND, key=len, reverse=True)) + ")"
_PLATFORM = "京东|天猫|淘宝|拼多多|抖音|快手|小红书|唯品会|苏宁|亚马逊|官网|屈臣氏|丝芙兰|免税店|专柜"
_PLATFORMS = f"(?:{_PLATFORM})(?:[、和及与](?:{_PLATFORM}))*"
# 叫法已经列全的成分。成分清单写学名、回答写俗名，只有这些才敢凭「清单里没有」下结论；
# 往里加之前先确认各种叫法都列上了，漏一个就会把对的说成错的
_INGREDIENTS = [names.split() for names in (
    "酒精 乙醇", "玻尿酸 透明质酸 透明质酸钠", "烟酰胺 尼克酰胺 维生素b3 vb3 b3", "维生素c 维c vc 抗坏血酸",
    "维生素e 维e ve 生育酚", "视黄醇 a醇 维a醇", "水杨酸 bha", "玻色因 羟丙基四氢吡喃三醇", "传明酸 凝血酸 氨甲环酸",
    "泛醇 维生素b5 vb5 b5 维生素原b5", "依克多因 四氢甲基嘧啶羧酸", "咖啡因 咖啡碱", "甘油 丙三醇")]
_SAME = {w: names[0] for names in (*_INGREDIENTS, ["精华", "精华液"], ["门店", "线下门店", "实体店", "线下店", "店铺", "实体门店"],
                                   ["网点", "服务网点", "售后网点", "售后服务网点", "售后点"], ["专柜", "线下专柜"]) for w in names}
_SINCE = re.compile(r"[从自]?(?P<y>20\d{2})年(?:(?P<m>\d{1,2})月(?:(?P<d>\d{1,2})[日号])?)?起(?!步)(?=.*元)")  # 「从 2026 年 3 月起售价 259 元」
_WHEN = re.compile(rf"^\D*{WHEN}")  # 「节能模式下，不支持远程控制」：管着后面的话，直到句号
_LEAD = re.compile(r"^(?:[:、()/ -]|的|其中|首先|其次|目前|现在|如今|据了解|\d+[.)])+")
_TRAIL = re.compile(
    r"(?:[:、()/ -]|的|是|为|有|了|在|仅|只|才|需|要|卖|高达|达到?|共计?|拥有|设有|提供|享受|享有|开设|目前|现在|如今|官方|完全|绝对|真正|全部|并|均|都|既|就|"
    r"已经?|一直|本身|整体|通常|一般|大多|普遍|主要|核心|其实|确实|不仅|不但|不只|任何|[每单一][瓶支件个])+$")  # 不删「还有」：说的是另一款
_PRONOUN = re.compile(r"(?:它|其|她家?|他家|该|这|此|本)(?:个|款|支|瓶|家)?(?:品牌|牌子|公司|产品|单品|品|款)?")


# ---------------------------------------------------------------- 拆成三元组
@dataclass
class _Context:
    """一段话里从前往后传的信息。"""
    default: str
    subject: str
    scope: frozenset[str] = frozenset()
    ingredient: str = ""
    year: str = ""

    def resolve(self, text: str) -> str:
        """主体。没写就沿用上文，代词也沿用上文。"""
        s = _TRAIL.sub("", _LEAD.sub("", text))
        if s and not _PRONOUN.fullmatch(s) and s != self.subject:
            self.subject, self.scope = s, frozenset()
        return self.subject


def parse_triples(text: str, default_subject: str) -> list[Triple]:
    """拆成三元组。没写主体的归 default_subject；看不懂的分句主体留空，只占个位置，不参与比较。"""
    text = normalize(text)
    if re.search(r"原价|划线价|吊牌价|市场价", text):  # 「原价 399，现价 299」的现价是打折价
        text = text.replace("现价", "活动价")
    ctx = _Context(normalize(default_subject), normalize(default_subject))
    out: list[Triple] = []
    limited = held = False
    opening = True

    def full_list(m: re.Match[str]) -> str:
        items = [_name(x) for x in re.split(r"[、,;]|和", m["items"])]
        items = [x for x in items if x]
        if len(items) < 3 or re.search(r"等\S*$", m["items"]):
            return m[0]
        subject = ctx.resolve(re.split(r"[,;。]", m["head"])[-1])
        out.extend(Triple(subject, "成分", x) for x in items)
        out.append(Triple(subject, "全成分", "、".join(items)))
        return ""

    # 成分清单里的逗号是分隔，不能先断句
    text = re.sub(r"(?P<head>[^。]*?)(?:全成分|完整成分|成分表|成分清单)(?:表|清单)?(?:为|是|:|包括|如下)+(?P<items>[^。]+)", full_list, text)
    pos = 0
    for m in SPLIT.finditer(text + "。"):
        clause, pos = text[pos:m.start()], m.end()
        clause, since = _since(ctx.year + clause)
        ctx.year = ""
        if not re.search(r"\w", clause):
            continue
        # 「冬季，甲耳机续航 5 小时」「在上海，甲品牌支持上门安装」：品牌名前面单独一句，多半是条件
        held |= bool(_WHEN.search(clause)) or opening and ctx.default not in clause and text.startswith(ctx.default or "\0", pos) and not re.search(_NOUN, clause)
        opening = m[0] in "。!?"
        limited |= bool(LIMIT.search(clause)) and not quantities(clause)
        if UNSURE.search(clause) or m[0] == "?":
            out.append(_unknown(clause))
            ctx.subject = ""
        elif years(clause) and not re.sub(r"[\d年月日约于在 ]", "", clause):
            ctx.year = clause  # 「2013 年，甲品牌成立」：年份单独成句，并到下一句
        else:
            limited |= (len(clause) <= 6 and any(t.quantity for t in out)  # 「199 元，旧款」
                        and not (quantities(clause) or _STRONG.search(clause) or _WEAK.search(clause)))
            got = _parse_clause(clause, ctx)
            out.extend(_unknown(clause) if held and not t.quantity else
                       replace(t, valid_from=since, rest=t.rest or "有条件" * (held and t.unit != "年")) for t in got)
        held = held and m[0] not in "。!?"
    if _LISTED.search(text):
        out = [_unknown(t.value) if t.attribute == "上市年份" else t for t in out]
    limited |= bool(CHARGING.search(text))
    if ctx.year:  # 「售价 199 元，2020 年」
        out.append(_unknown(ctx.year))
        limited = True
    sizes = {(t.subject, f"{t.quantity.lo:g}{t.unit}") for t in out if t.attribute in ("容量", "重量")}
    out = [replace(t, scope=frozenset(size for who, size in sizes if who == t.subject)) if t.attribute == "价格" and not t.scope else t
           for t in out]  # 「售价 459 元，50ml」：规格写在价格后面
    # 「199 元，限时活动」「续航 30 小时，开启 GPS 时」：条件写在另一句里，管的还是前面的数值。成立年份没有条件可言
    return [replace(t, rest=t.rest or "有条件") if limited and t.quantity and t.unit != "年" else t for t in out]


def _since(clause: str) -> tuple[str, str]:
    """「从 2026 年 3 月起售价 259 元」分成「售价 259 元」和生效日期。日期写错的留在原句里，当没看懂。"""
    m = _SINCE.search(clause)
    if m and (day := to_day(f"{m['y']}-{int(m['m'] or 1):02d}-{int(m['d'] or 1):02d}")):
        return clause[:m.start()] + clause[m.end():], day.isoformat()
    return clause, ""


def _unknown(clause: str) -> Triple:
    return Triple("", "描述", clause)


def _parse_clause(clause: str, ctx: _Context) -> list[Triple]:
    for parse in (_ingredients, _channel):
        if got := parse(clause, ctx):
            return got
    got = _products(clause, ctx) + _year(clause, ctx) + _numbers(clause, ctx)
    return got or _description(clause, ctx)


def _name(text: str) -> str:
    """成分名、产品名去掉修饰，不同叫法统一成一个。"""
    s = re.sub(r"[\s:()]", "", text)
    s = re.sub(r"^(?:任何|任意|大量|丰富的?|多种|各种|少量|微量|高浓度|高含量|高纯度|其他|有|了|的|一款)+", "", s)
    s = re.sub(r"(?:等|成分|物质|添加|残留|的|且|并|了)+$", "", s).replace("维他命", "维生素")
    return _SAME.get(s, s)


_CONTAIN = re.compile(
    r"(?P<neg>不再?含有?|不会?添加|不加(?!价)|未添加|未含|没有?添加|无添加|零添加|(?<![a-z\d.])0添加)|"
    r"(?P<pos>(?<![包隐饱不未])含有?(?![量税蓄义运])|富含|蕴含|添加了?(?=[^、])|成分(?:有|为|是|包括|包含|里有|:))")
_CONCENTRATION = re.compile(r"(?P<name>[^\d%]*?)的?(?:浓度|(?<!净)含量|添加量)[为是达到高约:]*(?=\d)")


def _ingredients(clause: str, ctx: _Context) -> list[Triple]:
    marks = list(_CONTAIN.finditer(clause))
    if not marks:
        head, rest = _split_head(clause, ctx, nouns_only=True)
        m = _CONCENTRATION.match(rest)
        percent = re.fullmatch(r"\d+(?:\.\d+)?%的?(?P<name>[^\d%]+)", rest)
        if not m and not percent:
            return []
        subject = ctx.resolve(head)
        if percent:
            return _contents(subject, rest, "+", ctx)
        name = _name(m["name"]) or ctx.ingredient
        return _contents(subject, name + rest[m.end():], "+", ctx) if name else [_unknown(clause)]
    before = re.sub(r"(?:的?(?:配方|成分))?(?:中|里面?)?$", "", _TRAIL.sub("", clause[:marks[0].start()]))
    if marks[0]["neg"] and not re.search(r"\w", clause[marks[0].end():]):  # 「甲精华酒精零添加」
        head, rest = _split_head(before, ctx, nouns_only=True)
        return _contents(ctx.resolve(head), rest, "-", ctx) or [_unknown(clause)]
    out = _numbers(before, ctx)  # 「甲精华 30ml 含烟酰胺」
    if clause[:marks[0].start()].endswith("("):  # 「续航 30 小时（含充电盒）」
        out = [replace(t, rest="含") for t in out]
    subject = out[-1].subject if out else ctx.resolve(before)
    for m, nxt in zip(marks, [*marks[1:], None]):
        text = clause[m.end():nxt.start() if nxt else None]
        out += _contents(subject, text, "-" if m["neg"] else "+", ctx, added="加" in m[0])
    return out or [_unknown(clause)]


_SERVING = re.compile(r"(?:/|每) ?(\d*(?:ml|毫升|g|克|[杯袋盒瓶份支片罐包勺]))")


def _contents(subject: str, text: str, polarity: str, ctx: _Context, added: bool = False) -> list[Triple]:
    out: list[Triple] = []
    serving = frozenset(s.replace("毫升", "ml").replace("克", "g") for s in _SERVING.findall(text))  # 「3.2g/100g」和「8g/杯」不能直接比
    text = _SERVING.sub("", text)
    for item in re.split(r"[、/+]|和|以及|及|与|或", text):
        found, raw = quantities(item), item
        for q in reversed(found):
            item = item[:q.start] + item[q.end:]
        few = polarity == "-" and re.match(r"大量|少量|微量|高浓度|高含量|高纯度|其他", item)  # 「不含大量酒精」不等于没有
        name = _name(re.sub(r"浓度|含量|添加量|高达|达到?|[为是:]", "", item))
        if not name:
            continue
        if added and re.search(r"[糖盐钠]$", name):  # 「不添加蔗糖」不等于不含，原料里可能本来就有
            name = "添加" + name
        ctx.ingredient = name
        # 「不含 5% 酒精」说不清是没有还是浓度不同；「含早餐 339 元」是价格
        if few or found and (polarity == "-" or len(found) > 1 or found[0].unit == "元"):
            out.append(_unknown(raw))
            continue
        out.append(Triple(subject, "成分", name, polarity=polarity))
        out += [_with_quantity(subject, f"{name}含量", q, serving) for q in found]
    return out


def _with_quantity(subject: str, attribute: str, q: Quantity, scope: frozenset[str] = frozenset()) -> Triple:
    single = q.lo == q.hi and not q.approx
    # 年份的原文里不带「约」，要补上：只存这几个字，读回来才知道是大概
    value = f"{q.lo:.6f}".rstrip("0").rstrip(".") if single else f"约{q.lo:g}" if q.unit == "年份" else q.text
    return Triple(subject, attribute, value, "年" if q.unit == "年份" else q.unit, "+", q, scope)


_SOLD = r"(?:均|都)?(?:有售|有卖|在售|销售|出售|售卖|开店|上架|购买|买到|可以买到|能买到|可购买|开设旗舰店)"
_CHANNEL_NEG = re.compile(rf"(?:尚未|暂未|并未|未|没有|没)(?:入驻|进驻|上架|在)(?P<a>{_PLATFORMS})(?:{_SOLD})?|"
                          rf"不在(?P<b>{_PLATFORMS}){_SOLD}|(?P<c>{_PLATFORMS})(?:买不到|不卖|不售|没有?售|没有?卖|无售|未上架)")
_ONLY = re.compile(r"(?<!不)[只仅]在|(?<!不)[只仅]入驻|唯一|独家")  # 「只在天猫销售」不等于「在天猫有售」
_OWN_SHOP = re.compile(r"官方|自营|直营|旗舰店|开店")  # 没开官方店，不等于没有卖
_CHANNEL_POS = re.compile(rf"(?:入驻|进驻|上架)了?(?P<a>{_PLATFORMS})|在(?P<b>{_PLATFORMS}){_SOLD}|(?P<c>{_PLATFORMS})(?:旗舰店)?{_SOLD}")


def _channel(clause: str, ctx: _Context) -> list[Triple]:
    for rx, polarity in ((_CHANNEL_NEG, "-"), (_CHANNEL_POS, "+")):
        if m := rx.search(clause):
            before = re.sub(r"(?:可以?|能够?)$", "", _TRAIL.sub("", clause[:m.start()]))
            rest = re.sub(r"^(?:官方|品牌)?旗舰店|\W|[的了]", "", clause[m.end():])  # 「没有在京东销售面霜」说的只是面霜
            if polarity == "-" and _OWN_SHOP.search(clause) or before and rest or _ONLY.search(clause):
                return [_unknown(clause)]
            subject = ctx.resolve(before or clause[m.end():])
            names = re.split("[、和及与]", m["a"] or m["b"] or m["c"])
            return [Triple(subject, "渠道", n, polarity=polarity) for n in names]
    return []


_LAUNCH = re.compile(r"(?P<neg>没有|没|从未|尚未|并未|未|不)?(?:推出|发布|上新|生产|主推|旗下(?:产品)?(?:有|包括|拥有)|卖(?![到出得点家])|做(?![到出成得工法事客活])|(?:产品线?|明星产品|代表产品)(?:有|包括|包含|是|为))"
                     r"(?(neg)过?|了?(?!过))(?P<names>.+)")  # 「卖过面膜」：可能已经停了


def _products(clause: str, ctx: _Context) -> list[Triple]:
    m = _LAUNCH.search(clause)
    if not m or quantities(m["names"]):
        return []
    before = clause[:m.start()]
    for y in years(before):
        before = before.replace(y.text, "")
    subject = ctx.resolve(re.sub(r"[于在]$", "", _TRAIL.sub("", before)))
    names = [_name(n) for n in re.split(r"[、和及与]", m["names"])]
    return [Triple(subject, "产品", n, polarity="-" if m["neg"] else "+") for n in names if n]


_FOUND = r"成立|创立|创办|创建|诞生|始创"
_RELEASE = r"上市|推出|发布|发售|首发|面世|问世|开售|上线"
_LISTED = re.compile(r"股|交易所|[港深上北]交所|ipo|敲钟|挂牌|纽交|纳斯达克|募资|市值")  # 公司股票上市，不是产品上市
_BRANDISH = re.compile(r"(?!\S*(?:[母子分]公司|[子副]品牌|[中日韩美英法]\S?公司|的))\S*(?:品牌|牌子|公司|企业|集团)$|$")


def _year(clause: str, ctx: _Context) -> list[Triple]:
    found = years(clause)
    if not found:
        return []
    y = found[0]
    rest = clause[:y.start] + clause[y.end:]
    verbs = list(re.finditer(f"{_FOUND}|{_RELEASE}", rest))
    if len(found) > 1 or len(verbs) != 1:
        return [_unknown(clause)]
    founding = bool(re.fullmatch(_FOUND, verbs[0][0]))
    before, after = rest[:verbs[0].start()], rest[verbs[0].end():]
    before = re.sub(r"由[^由]{1,12}$", "", before)
    place = re.search(r"在([^在]{2,8})$", before) if founding else None  # 「在某地成立」和品牌成立未必是一回事
    if place:
        before = before[:place.start()]
    before = re.sub(r"(?:于|在|自|从|早在|正式|首次|约|大约)+$", "", _TRAIL.sub("", before))
    scope = {place[1]} if place else set()
    if founding and (kind := re.search(r"公司|集团|企业|品牌|牌子", before[-2:])):  # 先有公司后有品牌，两个年份可以不同
        scope.add("品牌" if "牌" in kind[0] else "公司")
    after = re.sub(r"^(?:了|时间|年份|日期|[为是:]|至今|以来|左右|前后)+", "", after)
    if after[:1] in ("于", "在"):  # 「成立于上海」；「成立于 2018 年（母公司）」说的是母公司
        after = after[after.index("("):] if "(" in after else ""
    elif after.startswith("的") and _BRANDISH.fullmatch(after[1:]):  # 「2013 年成立的国货品牌」
        after = ""
    # 后面跟着别的东西，说的就是那个东西：「2018 年推出面霜」「2015 年成立研发中心」
    if founding and after and after == ctx.default:  # 「2013 年张三创立了甲」
        before, after = after, ""
    target = before + after.removeprefix("的")
    subject = ctx.resolve(target) if not after else (_TRAIL.sub("", target) if before else ctx.subject + after.removeprefix("的"))
    # 手机、汽车常常先发布，过几个月才上市；软件先上线，公司多年后才上市
    attribute = "成立年份" if founding else f"{verbs[0][0]}年份" if verbs[0][0] in ("发布", "上线") else "上市年份"
    return [_with_quantity(subject, attribute, y, frozenset(scope))]


_PRICE_WORDS = [
    ("活动价", PROMOTED),
    ("原价", r"原价|划线价|吊牌价|日常价|市场价|正价"),
    ("运费", r"运费|邮费|快递费|包邮"),
    ("价格", r"(?:官方|建议)?(?:零售价|指导价|售价|价格区间|价格带|价格|定价|标价|单价|价位|卖价|价钱|现价)"),
    ("优惠", r"满|减|省|返|券|补贴|便宜|贵|优惠|红包|赠|折"),
]
_SIZE_WORDS = {
    "ml": ("容量", r"净含量|容量|规格|体积"), "g": ("重量", r"净含量|净重|重量|规格|克重"), "mah": ("电池容量", r"电池容量|电池"),
    "英寸": ("屏幕尺寸", r"屏幕尺寸|屏幕"), "瓦": ("功率", r"充电功率|功率"), "mm": ("尺寸", r"尺寸|直径|厚度"),
}
_TIME_WORDS = {"交货周期": "交期", "交货期": "交期", "交货": "交期", "交期": "交期", "发货": "发货时间", "出货": "发货时间",
               "到货": "到货时间", "送达": "到货时间", "送到": "到货时间", "保质期": "保质期",
               "有效期": "保质期", "质保": "质保期", "保修": "质保期", "退货": "退货期", "退换": "退货期",
               **{w: f"{w}时长" for w in ("持妆", "续航", "防水", "保湿", "锁水", "留香")}}
_TIME = "|".join(_TIME_WORDS)
_PLACES = r"(?:线下|实体|服务|售后|维修|直营){0,2}(?:门店|店铺|网点|售后点|专柜)|实体店|线下店|直营店|城市|国家|省份"
# 按什么计价、按什么装。一瓶、一件就是整件商品，不用记
_PER = re.compile(r"(?:/|每|一(?=个月|[片盒袋杯张颗条粒包罐箱只对份套晚夜次天年月周节人瓶支件台部辆双]))个?(?P<unit>\d*[a-z]+|[\u4e00-\u9fff])")
_WHOLE = "瓶支件台部辆双"
_PIECES = re.compile(r"次抛|安瓶")  # 一盒很多支，单支的价格和容量不是整盒的
# 数值后面看得懂的话，其余的都算没看懂
_KNOWN_REST = re.compile(rf"^(?:[ :()/·-]|的|左右)*(?:(?:内|即可|就|可|能|无理由)*(?:{_TIME})|{_PLACES})?(?:[ :()/·-]|的|左右|(?:遍布|覆盖|分布在)?全国)*")
_PACK = re.compile(r"(?:\d+|[两二三四五六七八九十])(?:支|瓶|件|盒|片|只|对|套|份|袋|包|条|罐)")
# 两个数值中间的话：后一个的属性名、产品名，不算前一个没看懂的
_LABELS = re.compile("|".join([rf"\S*{_NOUN}", *(p for _, p in _PRICE_WORDS[:4]), *(p for _, p in _SIZE_WORDS.values()), _TIME]))


def _numbers(clause: str, ctx: _Context) -> list[Triple]:
    found = quantities(clause)
    out: list[Triple] = []
    sizes = {f"{q.lo:g}{q.unit}": q.end for q in found if q.unit in _SIZE_WORDS}
    end = 0
    for i, q in enumerate(found):
        before = clause[end:q.start]
        if i:  # 「有 30ml 和 50ml 两种」：「和」不是主体
            before = re.sub(r"^(?:[ 、]|以?及|[和与或])+", "", before)
        after = clause[q.end:found[i + 1].start if i + 1 < len(found) else None]
        end = q.end
        got = _attribute(q, before, after)
        if got is None:
            out.append(_unknown(clause))
            ctx.subject = ""  # 这一句没看懂，后面的数值也不敢认
            continue
        attribute, who = got
        rest = after if end == found[-1].end else re.sub(_LABELS, "", re.split(r"[、和及与或]", after)[0])
        if q.unit in ("ml", "g", "元") and not re.search(_NOUN, who):
            m = re.match(rf"[^,;]*?(?:{_NOUN})+", after)  # 「299 元的甲精华」「30ml 精华」
            who = _TRAIL.sub("", who) + re.sub(r"^(?:装|版|的)+", "", m[0]) if m else who
            rest = rest.removeprefix(m[0]) if m else rest
        scope: frozenset[str] = frozenset()
        if per := _PER.match(clause[end:]):
            rest = rest[per.end():]
            scope = frozenset() if per["unit"] in _WHOLE else frozenset([per["unit"]])
        if q.unit == "元":
            places = re.findall(_PLATFORM, who)
            who = re.sub(_PLATFORM, "", who)
            scope |= frozenset(places + _PACK.findall(clause))
            if per := re.search(r"(?:每个?(?:小时|公里|平方?米|节课|课时|学期|[\u4e00-\u9fff]))+$", who):  # 「每人每晚 688 元」就是「688 元/人/晚」，不是主体
                who = who[:per.start()]
                scope |= frozenset(re.findall(r"每个?(.)", per[0])) - set(_WHOLE)
        if re.search(rf"单[{_WHOLE}]", clause) or _PIECES.search(who) and re.search(rf"[/每一][{_WHOLE}]", clause):
            scope |= {"单支"}
        reach = "" if re.search("店|专柜|点", attribute) else "覆盖|遍布|布局|进驻|"  # 「覆盖 500 家门店」可能是别人的店
        who = re.sub(rf"承诺$|(?:下单|付款|拍下)后?$|(?:{reach}开了|在?全国(?:范围内?)?)+$", "", _TRAIL.sub("", who))
        if i and found[i - 1].unit in _SIZE_WORDS and who.strip() in ("装", "款", "版"):
            who = ""  # 「50ml 装 148 元」：「装」不是产品，说的还是前面那个
        subject = ctx.resolve(who)
        if sizes:
            ctx.scope = frozenset(sizes)
        # 「12 寸款 2999 元」「30ml 款重 50 克」：前面的规格也是条件
        scope |= ctx.scope if q.unit == "元" else frozenset(size for size, at in sizes.items() if at < q.start)
        q = _promise(attribute, q)
        rest = _KNOWN_REST.sub("", rest).rstrip("的了)")
        if q.unit in ("家", "个") and not rest:
            out.append(Triple(subject, "网点", attribute.removesuffix("数")))
        out.append(replace(_with_quantity(subject, attribute, q, scope), rest=rest))
    return out


def _promise(attribute: str, q: Quantity) -> Quantity:
    """「48 小时内发货」的承诺就是 48 小时。"""
    return replace(q, lo=q.hi) if attribute in ("发货时间", "到货时间") and q.hi != float("inf") else q


def _attribute(q: Quantity, before: str, after: str) -> tuple[str, str] | None:
    """(属性, 主体所在的文字)。属性词和数值之间只能隔虚词，否则不认。"""
    def split(pattern: str) -> tuple[re.Match[str], str] | None:
        found = list(re.finditer(pattern, before))
        if not found:
            return None
        m = found[-1]
        return (m, before[:m.start()]) if not _TRAIL.sub("", before[m.end():]) else None

    if before.endswith("每") or re.search(r"最[高低]", before[-2:] + q.text[:2]):  # 「每 100ml 含 5g 糖」是比例；「最高 599 元」是某一款
        return None
    if q.unit == "元":
        for attribute, pattern in _PRICE_WORDS:
            if re.search(pattern, before):
                got = split(pattern)
                return (attribute, got[1]) if got else None
        return ("优惠", before) if re.match(r"的?(?:优惠|券|红包|津贴|补贴|运费|定金)", after) else ("价格", before)
    if q.unit in _SIZE_WORDS:
        if re.match(r"[*×x]\d|.*(?:小样|赠|试用|体验)", after):
            return None
        attribute, pattern = _SIZE_WORDS[q.unit]
        got = split(pattern)
        if got and q.unit == "mm":  # 直径和厚度是两回事
            attribute = got[0][0]
        return attribute, got[1] if got else before
    if q.unit in ("小时", "工作日", "月"):
        if got := split(_TIME):
            return _TIME_WORDS[got[0][0]], got[1]
        m = re.match(rf"(?:内|的|即可|就|可|能|无理由)*(?P<w>{_TIME})", after)
        return (_TIME_WORDS[m["w"]], before) if m else None
    if q.unit in ("家", "个"):
        m = re.match(rf"的?(?P<w>{_PLACES})", after)
        if m:
            return _SAME.get(m["w"], m["w"]) + "数", before
        got = split(rf"(?P<w>{_PLACES})(?:数量|总数|数)?")
        return (_SAME.get(got[0]["w"], got[0]["w"]) + "数", got[1]) if got else None
    return ("比例", before) if q.unit == "%" else ("价格", before)  # 剩下的是外币


_STRONG = re.compile(r"是|主打|主要|主营|推出|拥有|专注|定位|提供|生产|旗下|擅长|开设|开通|设有")
_WEAK = re.compile(rf"不|未|没|无|零|(?<![a-z\d.])0(?=[^\d.])|有|为|{CAN}|适合|适用|支持|采用|属于|位于|来自|覆盖|在|以|具|很|非常|十分|较|更|最|超")


def _split_head(clause: str, ctx: _Context, nouns_only: bool = False) -> tuple[str, str]:
    """分出主体和后面的话。先认产品名，再认动词；都认不出来就都算主体。"""
    noun, strong = re.search(f"{_NOUN}+{FORM}?", clause), _STRONG.search(clause)
    if noun and not (strong and strong.start() < noun.start()):
        return clause[:noun.end()], clause[noun.end():]
    if nouns_only:
        return ("", clause)
    if m := strong or _WEAK.search(clause):
        return clause[:m.start()], clause[m.start():]
    return clause, ""


_POSITIVE = re.compile(r"^(?:(?:中|里面?)(?=[有没无])|(?:开设|开通|设有)了?|不仅|不但|不只|不光|不单|具有|具备|拥有|带有|能够?|可以?|会|有|是|很|非常|十分|特别|比较|较|更|超|都|也|均|还|真正|完全|并|支持)+")
_HAVING = re.compile(r"^(?:具有|具备|拥有|带有|能够?|可以?|会|有|支持)+")  # 否定词后面只去掉这些；「不完全防水」不等于「不防水」
_NEGATIVE = re.compile(r"^(?:并不是|并非|不是|不具有|不具备|不能够?|不可以?|不会|无法|并?没有|并?不|没|未|(?P<list>无(?![线刷叶纺])|零(?!售)|0(?=[^\d.]))|非(?!常))")
_EFFECT = re.compile(r"(?:的?(?:功效|效果|功能|作用|能力|性能)|的|了|成分|添加)+$")


def _description(clause: str, ctx: _Context) -> list[Triple]:
    """剩下的文字：主体 + 一句话的肯定或否定。只有字面完全一致时才会比出结果。"""
    head, rest = _split_head(clause, ctx)
    if not rest and len(clause) <= 4 and re.search(f"{_NOUN}$", ctx.subject):
        rest = clause  # 「甲眼线笔：防水，防汗，0.5ml」：产品后面跟着的短语说的还是它
        head = ""
    if not rest:
        known = head == ctx.default
        ctx.subject = head  # 可能是单独一个主体，也可能是看不懂的话；看不懂时后面的主体自然对不上
        return [] if known or re.search(f"{_NOUN}$", head) else [_unknown(clause)]
    subject = ctx.resolve(head)
    out: list[Triple] = []
    shared = "+"
    for part in re.split(r"、|(?<=[^\d.])(?=0[^\d.%]|无(?![线刷叶纺]))", rest.lstrip(":( ")):  # 「0 酒精 0 香精」是两项
        part = _POSITIVE.sub("", part)
        m = _NEGATIVE.match(part)
        if m:
            part = _HAVING.sub("", part[m.end():])
            shared = "-" if m["list"] or m[0].endswith("没有") else "?"  # 「无 A、B」都没有；「不 A、B」管不管 B 说不清
        value = _EFFECT.sub("", part)
        polarity = "-" if m else shared
        if not value or polarity == "?" or _NEGATIVE.match(value):
            out.append(_unknown(clause))
        else:
            out.append(Triple(subject, "描述", _SAME.get(value, value), polarity=polarity))
    return out


# ---------------------------------------------------------------- 比较
_CATEGORY = {**dict.fromkeys(["价格", "原价", "活动价", "优惠", "运费"], "价格区间"),
             **dict.fromkeys(["产品", "容量", "重量", "电池容量", "屏幕尺寸", "功率", "尺寸", "保质期", "质保期"], "主营产品线"),
             **dict.fromkeys(["成立年份", "上市年份", "发布年份", "上线年份"], "成立年份"),
             **dict.fromkeys(["发货时间", "到货时间", "交期"], "交期"),
             **dict.fromkeys(["网点", "门店数", "网点数", "专柜数", "直营店数", "城市数", "国家数", "省份数"], "服务网点"),
             "渠道": "渠道", "成分": "成分"}
_RULE_ONLY = {"价格区间", "成立年份", "交期"}  # 没有数值就没法对照，也不问模型
_PROMOTION = re.compile(r"价格|售价|促销|优惠|折扣|活动价|库存|现货")
# 品牌名前面只能是这些介绍的话。「旅行装甲精华」「开启降噪时甲耳机」说的是特定情况，「仿甲精华」说的是别的东西
_INTRO = re.compile(r"(?:国货|国产|知名|老牌|新锐|护肤|彩妆|美妆|数码|家电|食品|品牌|例如|比如|关于|对于|目前|现在|以及|其中|选择|购买|入手|推荐|这款|该|像|如|的|是|在|\W)*")


def _category(t: Triple) -> str | None:
    return "成分" if t.attribute.endswith("含量") else _CATEGORY.get(t.attribute)


def _key(subject: str, brand: list[str]) -> str | None:
    """主体统一成「品牌下的哪个产品」：空串是品牌本身，「*」是全线产品，「*面霜」是全部面霜，None 是不知道在说谁。"""
    if not subject:
        return None
    names = "|".join(map(re.escape, brand))
    s = re.sub(rf"({names})\([a-z][a-z .&'-]*(?:\)|$)", r"\1", subject)  # 「甲（英文名）」
    if hits := find_mentions(s, brand):
        before, s = re.sub(names, "", s[:hits[-1]["start"]]), s[hits[-1]["start"] + len(hits[-1]["text"]):]
        if not _INTRO.fullmatch(before) and (s or re.search(r"[^a-z .&'-]", before)):  # 「英文名 + 甲」也是品牌本身
            return None
    s = re.sub(r"[\s:()·、/-]", "", s)
    s = re.sub(r"^(?:的|牌|家的|品牌|公司|旗下|自有品牌|这款|该款|此款|它|其)+", "", s)
    if m := re.match(r"(?:全线|全系列?|所有|全部)的?(?:在售)?(?:产品线?|商品|单品|系列|型号|[机车]型|款式|设备|机器)?", s):
        return "*" + s[m.end():]
    s = re.sub(r"^(?:产品|彩妆品牌|国货品牌)$", "", s)
    return _SAME.get(s, s)


def _in_full_line(subject: str, brand: list[str]) -> bool:
    """「全线产品不含酒精」管不管得到它：得是目标品牌现在的产品，不是别家的、旧版的、瓶盖之类的。"""
    if not find_mentions(subject, brand) or re.search(r"竞品|对手|同类|其他|兄弟|姐妹|平替|[和与跟]|不[同是]|并非|[旧老前]|早期|初代|上一?代", subject):
        return False
    return bool(re.search(rf"(?:^|\*|产品|{_NOUN})$", _key(subject, brand) or "?"))


def _who(subject: str, brand: list[str], names: Names) -> str | None:
    """主体换成 _key，产品再统一叫法：「s3 扫拖机器人」「s3」是一个；「三文鱼主食罐每罐」就是「三文鱼主食罐」。"""
    key = _key(subject, brand)
    return re.sub(r"(?<=(.))[每一]\1$", "", names.one(key)) if key else key


def _fact_triples(fact: dict[str, Any], brand: list[str], names: Names) -> list[Triple]:
    """事实拆成三元组，主体换成 _who。存好的 triples 优先；原文改过、还没人重看的那些先不用。"""
    if fact.get("triples_stale"):
        return []
    entity = normalize(str(fact.get("entity") or ""))
    rows = [_from_stored(t) for t in fact["triples"]] if fact.get("triples") is not None else \
        parse_triples(str(fact.get("fact") or ""), entity)  # 没写是谁的，就当不知道
    other = entity if entity and not find_mentions(entity, brand) else ""
    return [replace(t, subject=_who(other + t.subject if other and t.subject and other not in t.subject
                                    and not find_mentions(t.subject, brand) else t.subject, brand, names)) for t in rows]


TEXT_ATTRIBUTES = ("成分", "全成分", "产品", "渠道", "网点", "描述")  # 值是文字，里面有数字也不当数值比


def read_quantity(attribute: str, value: str, unit: str) -> Quantity | None:
    """「299」加「元」、「约 300 元」都认；整段文字都是数值才算。"""
    text, whole = normalize(value), normalize(value + unit)
    if attribute in TEXT_ATTRIBUTES:
        return None
    if attribute.endswith("年份"):
        return next(iter(years(whole)), None)
    if unit in BASE_UNITS and re.fullmatch(r"\d+(?:\.\d+)?", text):
        return Quantity(float(text), float(text), unit, whole, 0, len(whole))
    return next((_promise(attribute, q) for s in (text, whole) for q in quantities(s) if q.text == s), None)


def _from_stored(t: dict[str, Any]) -> Triple:
    value, unit, attribute = (str(t.get(k) or "") for k in ("value", "unit", "attribute"))
    text = normalize(value)
    extra = {"polarity": str(t.get("polarity") or "+"), "scope": frozenset(t.get("scope") or ()), "rest": str(t.get("rest") or ""),
             **{k: str(t.get(k) or "")[:10] for k in ("valid_from", "valid_to")}}
    subject = normalize(str(t.get("subject") or ""))
    if q := read_quantity(attribute, value, unit):
        return replace(_with_quantity(subject, attribute, q), **extra)
    return Triple(subject, attribute, _SAME.get(text, text) if attribute == "描述" else _name(text), unit, **extra)


def _when(t: Triple, day: str) -> str:
    return "past" if t.valid_to and t.valid_to < day else "future" if t.valid_from > day else "now"


def _relate(c: Triple, f: Triple) -> str | None:
    """说法和事实的关系：same、different、unsure；说的不是一回事返回 None。c、f 的主体都已换成 _key。"""
    if c.subject is None or f.subject is None:
        return None
    if c.subject != f.subject and not (f.subject.startswith("*") and c.subject.endswith(f.subject[1:]) and not c.quantity):
        return None
    if c.quantity or f.quantity:
        if (not c.quantity or not f.quantity or c.attribute != f.attribute or c.quantity.unit != f.quantity.unit
                or "-" in (c.polarity, f.polarity)):
            return None
        got = compare(c.quantity, f.quantity)
        odd = c.scope ^ f.scope
        if got == "different" and (c.rest or f.rest or odd and odd not in ({"公司"}, {"品牌"})):  # 限定条件没对上，数值不同很正常
            return None
        if got == "same" and c.rest and c.rest != f.rest:  # 「500ml（学生专享）」
            return "unsure"
        return None if got == "same" and c.scope and f.scope and c.scope.isdisjoint(f.scope) else got
    if f.attribute == "全成分" and c.attribute == "成分":
        return _in_full_list(c, f.value.split("、"))
    if c.value != f.value or "产品" in (c.attribute, f.attribute) and c.attribute != f.attribute:
        return None
    return "same" if c.polarity == f.polarity else "different"


def _in_full_list(c: Triple, items: list[str]) -> str:
    if c.value in items:
        return "same" if c.polarity == "+" else "different"
    names = next((names for names in _INGREDIENTS if names[0] == c.value), [])
    if not names or any(n in x or x in n for n in names for x in items):  # 「抗坏血酸葡糖苷」算不算维 C，说不准
        return "unsure"
    return "different" if c.polarity == "+" else "same"


def _in_products(c: Triple, products: list[str], complete: bool) -> str:
    """产品名在不在清单里。只有清单标明完整、又没有同一类产品时，才能说「没有这个产品」。"""
    absent = "different" if c.polarity == "+" else "same"
    present = "same" if c.polarity == "+" else "different"
    if any(c.value == p or c.value in p for p in products):
        return present
    kind, *others = [_KIND.get(m[0]) if (m := re.search(rf"{_NOUN}$", name)) else None for name in (c.value, *products)]
    # 清单里有同类产品时，「哑光面霜」「小蓝瓶精华」可能只是它的形容或俗名；只写型号的也看不出是不是这一类
    if not complete or kind in (None, _BUNDLE, *others) or None in others:
        return "unsure"
    return absent


def judge_claim(claim: str, category: str, facts: list[dict[str, Any]], brand_words: list[str],
                llm: LLM | None = None, day: date | None = None) -> Verdict:
    """一条说法对照品牌事实库。数值、肯定否定、清单用规则判，其余文字交给 llm（没给就查不到）。

    day 是回答采集那天，有效期按它算；不传就按今天。
    """
    brand = [w for w in map(normalize, brand_words) if w] or [""]
    today = (day or to_day(datetime.now(timezone.utc))).isoformat()
    names = naming.learn(facts, brand, _MAIN_KINDS)
    claim, asked = names.full(claim), claim
    if category:  # 事实之间查冲突时不带类别：品牌质保 2 年、某款质保 5 年可以同时成立
        claim = _brand_promise(claim, facts, brand, names)
    parsed = [_unknown(t.value) if _when(t, today) == "future" else t for t in parse_triples(claim, brand[0])]
    mine = [t for t in parsed if _category(t) == category]
    focus = [(replace(t, subject=_who(t.subject, brand, names)), _in_full_line(t.subject, brand)) for t in mine or parsed]
    if names.another(claim):  # 拆句子时在产品名那里断开，后面的「+」「二代」丢了
        focus = [(replace(c, subject=None) if any(c.subject == re.sub(r"\s", "", n) for _, n in names.titles) else c, covered) for c, covered in focus]
    timely = category == "价格区间" or not mine and bool(_PROMOTION.search(claim))
    dated = [(f, t, _when(t, today)) for f in facts for t in _fact_triples(f, brand, names)]
    known, past, coming = ([(f, t) for f, t, at in dated if at == when] for when in ("now", "past", "future"))
    # 有一项不在有效期内，或者要点等人重看，整条原文和产品清单都不能当依据
    off = {id(f) for f, _ in (*past, *coming)} | {id(f) for f in facts if f.get("triples_stale")}
    set_aside = _plain(" ".join([t.value for _, t in (*past, *coming)] + [f"{f.get('fact')} {f.get('products') or ''}" for f in facts if id(f) in off]))
    facts = [f for f in facts if id(f) not in off]
    lists = [(f, [_strip_brand(p, brand) for p in f["products"]]) for f in facts
             if isinstance(f.get("products"), list) and _key(normalize(str(f.get("entity") or "")) or brand[0], brand) == ""]

    results = []
    unsettled: list[dict[str, Any]] = []  # 规则说不准有没有这个产品的完整清单，要给模型看
    for c, covered in focus:
        now, was, later = ([(f, t, _relate(c, t)) for f, t in rows if covered or not (t.subject or "").startswith("*")] for rows in (known, past, coming))
        seen = [(f, rel) for f, _, rel in now]
        if c.attribute == "产品" and c.subject == "":
            named = replace(c, value=_strip_brand(c.value, brand))
            seen += [(f, _in_products(named, items, f.get("product_list_complete") is True)) for f, items in lists]
        by = {rel: f for f, rel in reversed(seen)}
        rel = "same" if "same" in by else "unsure" if "unsure" in by else "different" if "different" in by else None
        if rel == "same" and _which(c, [(t, r) for _, t, r in now]):
            rel = "unsure"
        f, error = by.get(rel), None
        was = [t for _, t, r in was if r == "same"]
        if rel in (None, "different") and (new := _replaced(c, was, [(f, t) for f, t, _ in now])):
            rel, f, error = "different", new, "outdated"
        elif rel == "different" and was:  # 清单里没有、但以前确实卖过的产品：不是编造；「2025 年推出」说的是当年，也不算过时
            launch = c.attribute == "产品" and any(t.attribute.endswith("年份") for t in parsed)
            rel, error = ("unsure", None) if launch else (rel, "outdated")
        if rel == "different" and any(r == "same" for *_, r in later):  # 说的是还没生效的新值，不算说错
            rel = "unsure"
        # 以前卖过、快要卖的，现在的清单里没有很正常；说「没有推出」的，清单里没有也不是说错
        if c.attribute == "产品" and c.polarity == "+" and _plain(_strip_brand(c.value, brand)) not in set_aside:
            unsettled += [f for f, r in seen if r == "unsure" and f.get("product_list_complete") is True and f not in unsettled]
        results.append((c, rel, f, error))

    year = int(today[:4])
    # 「有 30ml 和 50ml 两种」而库里只有 30ml：对上一个，另一个可能是库里没录全，不算矛盾
    held = {(c.subject, c.attribute) for c, rel, *_ in results if rel in ("same", "unsure") and c.quantity}
    unread = any(t.attribute == "描述" for t in parsed)  # 还有没看懂的话，可能是在补充说明：「续航 30 小时，开启 GPS 时」
    for c, rel, f, error in results:
        if rel != "different":
            continue
        if c.quantity:
            doubt = unread or (c.subject, c.attribute) in held or _unread_number(c.quantity, f, known, year) or _narrower(c, f, known)
        else:  # 「支持传真，视配置而定」「支持传真，需加装模块」
            doubt = (unread and (c.attribute == "产品" or any(t.attribute == "描述" and not t.subject for t in parsed))
                     or _conditional(claim) or _conditional(str(f.get("fact") or "")))
        if not doubt:
            return Verdict(CONTRADICTED, f.get("fact_id"), error or _error_type(c, f, known, year), "rule", str(f.get("fact") or ""), timely)
    if results and all(rel == "same" and _only(claim, f) for _, rel, f, _ in results) and not _conditional(claim):
        f = next((f for c, _, f, _ in results if c.quantity), results[0][2])
        return Verdict(SUPPORTED, f.get("fact_id"), None, "rule", str(f.get("fact") or ""), timely)
    if all(rel is None for _, rel, *_ in results) and (got := _by_sentence(claim, category, facts, brand, year)):
        verdict, f, error = got
        return Verdict(verdict, f.get("fact_id"), error, "rule", str(f.get("fact") or ""), timely)
    if llm is None or category in _RULE_ONLY or any(c.quantity for c, _ in focus):
        return Verdict(UNVERIFIED, basis="资料里没有能直接对照的内容", time_sensitive=timely)
    return replace(_ask(asked, claim, category, facts, unsettled, brand, names, {c.subject for c, _ in focus} - {None}, llm), time_sensitive=timely)


# 品牌对所有产品的承诺，按种类分。「起售价」「试用装」不是
_PROMISES = [re.compile(p) for p in ("质保|保修|包修", "发货|出货", "试用(?![装品价])", "起[售订](?!价)", "退货|退换|换货")]
# 资料写了只管一部分产品、一部分情况
_PARTLY = re.compile(r"仅|只|限|除|部分|一般|通常|大多|多数|某些|个别|指定|以外|不包括|不含|其他|其余|现货|预售|定制|会员|新客|新用户|首次|首单|订单|活动|大促|注册|延长|延保|加购|[商家]用|(?<!付)款|型|版|系列|"
                     rf"渠道|线[上下]|门店|旗舰店|专柜|{_PLATFORM}")


def _brand_promise(claim: str, facts: list[dict[str, Any]], brand: list[str], names: Names) -> str:
    """「K1 质保 5 年」要能和「沐野质保 2 年」比：没有哪个产品另有规定时，把产品名去掉，当成品牌的承诺。

    只管质保、发货、试用、起售、退换；价格、参数、成分每款都不同，不能这样推。
    """
    said = names.about(claim)
    kinds = [rx for rx in _PROMISES if rx.search(claim)]
    units = {q.unit for q in quantities(names.instead(claim, ""), more=True)}  # 「K1 7 天」连着读，7 会被当成型号的一部分
    if not said or len(kinds) != 1 or SPLIT.search(claim.rstrip("。!;")) or units & {"元", "%"}:
        return claim
    general, values = "", set()
    for f in facts:
        text = normalize(str(f.get("fact") or ""))
        if not kinds[0].search(text):
            continue
        values |= _promised(claim, units, text, kinds[0])
        if names.find(text) or _PARTLY.search(text) or _conditional(text):  # 别的产品有自己的规定，这个产品可能也有，只是没录
            return claim
        for owner in {t.subject for t in _fact_triples(f, brand, names)} - {None}:
            if names.covers(owner, said):
                general = owner
            elif re.search(rf"(?:{names.words.kind})$", owner):  # 说的是另一类产品
                return claim
    moved = names.instead(claim, general)
    # 「质保 2 年，海外购买的质保 1 年」：看不出 K1 归哪个数管。说法自己写明「整机」「电池」的，能对上那一项
    named = {_who(t.subject, brand, names) for t in parse_triples(moved, brand[0]) if t.quantity} - {None, "", general}
    return claim if len(values) > 1 and not named else moved


def _promised(claim: str, units: set[str], text: str, kind: re.Pattern[str]) -> set[float]:
    """资料给这种承诺写了哪几个数，以前的不算。"""
    out: set[float] = set()
    for part in re.split(r"[,;。()]", text):
        other = set(re.findall("[退换]", part))  # 「7 天无理由退货，30 天质量问题换货」是两种承诺
        if not PAST.search(part) and (kind.search(part) or not re.search(_TIME, part)) and not (other and not other & set(claim)):
            out |= {q.lo if q.hi == float("inf") else q.hi for q in quantities(part, more=True) if q.unit in units}
    return out


def _only(claim: str, fact: dict[str, Any]) -> bool:
    """说法说「只支持刷卡」，资料也得说只支持。「5 只装」「只要 299 元」不是这个意思。"""
    said, known = (re.search(r"(?<!不)[只仅](?!\D{0,6}\d)", re.sub(r"(?<![a-z\d])[\d一二两三四五六七八九十几每这那单整]+只", "", normalize(x)))
                   for x in (claim, str(fact.get("fact") or "")))
    return not known if NOT_ONLY.search(claim) else bool(known or not said)


def _conditional(text: str) -> bool:
    """有一个分句是条件：「低温环境下」「需加装模块」「视配置而定」。"""
    return any((NEEDS.search(x) or LIMIT.search(x) or UNSURE.search(x)) and not quantities(x) for x in SPLIT.split(normalize(text)))


def _by_sentence(claim: str, category: str, facts: list[dict[str, Any]], brand: list[str], year: int) -> tuple[str, dict[str, Any], str | None] | None:
    """三元组没法比的，逐句对照原文。人改过要点的，用要点拼成句子来比。"""
    ours, others = [], []
    for f in facts:
        entity, text = normalize(str(f.get("entity") or "")), str(f.get("fact") or "")
        who = _key(entity, brand)
        if who is None:
            continue
        if find_mentions(entity, brand):
            if who not in re.sub(r"\s", "", normalize(text)):  # 主体填的是某个产品或子品牌，原文没写是谁
                text = entity + text
            ours.append((f, [_sentence(t) for t in f["triples"] if not (t.get("scope") or t.get("rest"))]
                         if f.get("triples_edited") else [text]))
        else:
            others.append((entity, text))
    words = sentences.learn([f for f, _ in ours], brand, _MAIN_KINDS)
    got = sentences.judge(claim, ours, others, words, year, category == "价格区间")
    return None if got and got[0] == CONTRADICTED and category == "成立年份" else got


def _sentence(t: dict[str, Any]) -> str:
    words = "" if t["attribute"] in TEXT_ATTRIBUTES else t["attribute"]
    return f"{t['subject']}{'没有' if t.get('polarity') == '-' else ''}{words}{t['value']}{t.get('unit') or ''}"


def _replaced(c: Triple, was: list[Triple], known: list[tuple[dict[str, Any], Triple]]) -> dict[str, Any] | None:
    """was 是说法对得上的旧值。同一主体、同一属性、同样条件下又有了不一样的新值时，返回新值所在的事实。

    换了一家店、多了一种成分不算新值，写明「不含」才算（见 _relate）。
    说法没写规格时按旧值的规格算；比旧值多出条件或看不懂的话（「学生专享」），就拿不准是不是同一件事。
    """
    for old in was:
        if not c.scope <= old.scope or c.rest != old.rest:
            continue
        for f, new in known:
            if new.scope == old.scope and _relate(replace(c, scope=old.scope), new) == "different":
                return f
    return None


def _unread_number(q: Quantity, fact: dict[str, Any], known: list[tuple[dict[str, Any], Triple]], year: int, past: bool = False) -> bool:
    """资料里有这个数，只是没看懂说的是什么：「续航 8 小时，配合充电盒 30 小时」。past 只找写明是以前的：「此前售价 299 元」「2025 年售价 299 元」。"""
    # 「学生认证后 12 元」「上市时 3499 元」：主体其实是条件，也算没看懂
    mine = [t for f, t in known if f is fact]
    unread = [(t.subject, [t.quantity]) for t in mine if t.quantity and re.search(r"[时后下](?:每.|[高宽长厚重])*$", t.subject or "")]
    unread += [(part, quantities(part)) for t in mine if t.attribute == "描述"
               for part in (re.split(r"[()]", t.value) if past else [t.value])]  # 「质保 2 年（此前为 1 年）」：旧的只是 1 年
    return any(other.unit == q.unit and compare(q, other) == "same" for text, found in unread if is_past(text, year) == past for other in found)


def _which(c: Triple, seen: list[tuple[Triple, str | None]]) -> bool:
    """资料分了情况、数值不同，说法没说是哪种：「80 元（平日），120 元（周末）」。"""
    if not c.quantity or c.scope or c.rest:
        return False
    return (all(t.scope or t.rest for t, rel in seen if rel == "same")
            and any((t.subject, t.attribute, t.unit) == (c.subject, c.attribute, c.unit) and compare(c.quantity, t.quantity) == "different"
                    for t, _ in seen if t.quantity))


def _narrower(c: Triple, fact: dict[str, Any], known: list[tuple[dict[str, Any], Triple]]) -> bool:
    """这个数是更细的一种情况的：「年卡 2599 元，学生年卡 1999 元」「年卡 2599 元，学生 1999 元」。另一款产品、另一个版本的不算。"""
    return any(t.subject and t.subject != c.subject and (t.attribute, t.unit) == (c.attribute, c.unit) and t.quantity and compare(c.quantity, t.quantity) == "same"
               and (c.subject and t.subject.endswith(c.subject)
                    or f is fact and t.unit == "元" and t.subject[-1] != c.subject[-1:] and not re.search(rf"\d|{_NOUN}$|{PAST.pattern}", t.subject))
               for f, t in known)


def _strip_brand(name: str, brand: list[str]) -> str:
    s = normalize(str(name))
    for w in sorted(brand, key=len, reverse=True):
        s = s.replace(w, "") if w else s
    return _name(s)


def _error_type(c: Triple, fact: dict[str, Any], known: list[tuple[dict[str, Any], Triple]], year: int) -> str:
    if c.attribute == "产品" and c.polarity == "+" and isinstance(fact.get("products"), list):
        return "fabricated"
    if c.quantity and _unread_number(c.quantity, fact, known, year, past=True):
        return "outdated"
    elsewhere = any(t.subject not in (None, c.subject) and _relate(replace(c, scope=t.scope), replace(t, subject=c.subject)) == "same"
                    for _, t in known if t.attribute == c.attribute)
    return "confusion" if elsewhere else "factual"


# ---------------------------------------------------------------- 文字类：本地模型
_MAX_FACTS = 8
_JUDGE_SYSTEM = (
    "你是事实核对员。只根据给出的品牌资料，判断一条说法对不对。不要用资料以外的知识。\n"
    "先抄依据，再下结论：\n"
    '1. "basis"：从资料里逐字抄下和这条说法直接有关的一句，要带上「不」「没有」这类否定词；没有就填空字符串。\n'
    '2. "verdict"：\n'
    "   supported：资料明确说了同样的意思；\n"
    "   contradicted：资料里有明确相反的内容，而且说的是同一个产品、同一件事；\n"
    "   unverified：资料没提到、只提到一部分、说的是别的产品，或者拿不准。拿不准一律填 unverified。"
    "成分有俗名和学名，名字对不上不等于没有。"
    "资料写明产品清单完整时，清单里没有的产品填 contradicted、fabricated；如果可能只是清单里某款产品的形容或俗名，或者说的不是产品（计划、活动、卖点），填 unverified。\n"
    '3. "error_type"：只在 contradicted 时填，其余填 null。factual 事实不符；outdated 说的是旧情况；'
    "confusion 把别的产品或品牌的特点安过来；overclaim 夸大功效；bad_comparison 比较不成立；fabricated 编造。\n"
    '只输出 JSON：{"basis": "", "verdict": "", "error_type": null}'
)


def claim_llm_on(base: str) -> bool:
    """文字类说法要不要交给模型（环境变量 GEO_CLAIM_LLM）。这一步会发品牌资料，没填时只有本机和内网的模型才用。"""
    value = os.environ.get("GEO_CLAIM_LLM") or ("on" if is_local(base) else "off")
    if value not in ("on", "off"):
        raise RuntimeError(f"环境变量 GEO_CLAIM_LLM 只能是 on 或 off，现在是「{value}」")
    return value == "on"


def _plain(text: str) -> str:
    return re.sub(r"[\W_]", "", normalize(text))


def _pairs(text: str, brand: list[str]) -> set[str]:
    s = _plain(text)
    for w in brand:
        s = s.replace(w, " ") if w else s
    return {s[i:i + 2] for i in range(len(s) - 1) if " " not in s[i:i + 2]}


def _ask(asked: str, claim: str, category: str, facts: list[dict[str, Any]], lists: list[dict[str, Any]], brand: list[str], names: Names,
         subjects: set[str], llm: LLM) -> Verdict:
    """只给模型看和说法有两个相连的字相同的资料，一条都没有就不问。lists 是完整的产品清单，不看字面，都给。

    asked 是原来的说法，给模型看；claim 是产品名换成全名以后的，用来检查模型的结论。
    """
    want = _pairs(claim, brand)
    ranked = sorted(((len(want & _pairs(str(f.get("fact") or ""), brand)), i, f) for i, f in enumerate(facts)),
                    key=lambda x: (-x[0], x[1]))
    # 原文不一定写了清单完整、有哪些产品，补在后面
    near = [{**f, "fact": f"{f['fact']}（完整产品清单：{'、'.join(f['products'])}）"} for f in lists]
    near = (near + [f for n, _, f in ranked if n and f not in lists])[:_MAX_FACTS]
    if not near:
        return Verdict(UNVERIFIED, basis="资料里没有相关内容")
    listed = "\n".join(f"{i}. {f['fact']}" for i, f in enumerate(near, 1))
    try:
        out = llm(_JUDGE_SYSTEM, f"类别：{category}\n说法：{asked}\n\n资料：\n{listed}")
    except LLMError:
        return Verdict(UNVERIFIED, basis="模型没有返回可用的结果")
    verdict, basis = out.get("verdict"), out.get("basis")
    if verdict == UNVERIFIED:
        return Verdict(UNVERIFIED, method="llm", basis="资料里没有相关内容")
    found = _quoted(basis, near, brand) if verdict in (SUPPORTED, CONTRADICTED) and isinstance(basis, str) else None
    if found is None:
        return Verdict(UNVERIFIED, basis="模型给的依据在资料里找不到")
    fact, about = found[0], names.about_quote(*found[1:])
    if not _same_product(claim, verdict == CONTRADICTED, fact, about, brand, names, subjects):
        return Verdict(UNVERIFIED, basis="模型用了别的产品的资料")
    rest, known = names.strip(claim), names.strip(fact["fact"])  # 「云脊 2」里的 2 不是说法的数字
    if verdict == CONTRADICTED and has_number(re.sub("一年(?:到头|四季)", "", rest)):
        return Verdict(UNVERIFIED, basis="说法里有数字，不由模型判矛盾")
    if not same_numbers_text(rest, known):
        return Verdict(UNVERIFIED, basis="说法里的数字在依据里找不到")
    if verdict == CONTRADICTED and _nothing_opposite(claim, basis, names):
        return Verdict(UNVERIFIED, basis="模型判矛盾，但依据和说法是同样的意思")
    error = out.get("error_type")
    error = error if isinstance(error, str) and error in ERROR_TYPES else "factual"
    return Verdict(verdict, fact.get("fact_id"), error if verdict == CONTRADICTED else None, "llm", basis.strip())


def _same_product(claim: str, opposite: bool, fact: dict[str, Any], about: set[str | None], brand: list[str], names: Names, subjects: set[str]) -> bool:
    """说法和依据说的是同一个产品。about 是依据那一段提到的产品；opposite 是要判矛盾，得更有把握。"""
    theirs = {t.subject if t.subject == "*" else t.subject.removeprefix("*") for t in _fact_triples(fact, brand, names) if t.subject is not None}
    listing = isinstance(fact.get("products"), list)
    if said := names.about(claim):
        if listing:  # 清单只说明有哪些产品，说不了某个产品怎么样
            return False
        return said in about if about else any(t in ("*", said) or names.covers(t, said) for t in theirs)
    mentioned = names.mentions(claim)
    if names.another(claim) or not listing and (None in mentioned or names.stranger(claim)):  # 「K1 Pro」：拆句子时可能只认出「K1」
        return False
    if naming.VERSUS.search(claim) and (listing or not mentioned <= about or len(mentioned) < 2 and not naming.VERSUS.search(normalize(fact["fact"]))):
        return False  # 比较的话，依据里得两边都有
    if not listing and mentioned and about and (not mentioned & (about - {None}) or len(mentioned - {None}) > 1 and not mentioned <= about):
        return False
    if subjects & theirs or "*" in theirs or "" in subjects and listing:
        return True
    return not opposite and not (subjects and theirs)


_FILLER = re.compile(r"[的了是为有用在由于和也都还能]|采用|使用|支持|具有|具备|可以|能够|材质|材料|功能|目前|现在")
_NO = re.compile("[不没未无非免勿禁]|停产|停售")


def _nothing_opposite(claim: str, basis: str, names: Names) -> bool:
    """说法里的字在依据的一句里都有，肯定否定也一样：「帐杆材质是铝合金」和「铝合金帐杆」。这样的不可能是矛盾。"""
    said, text = names.about(claim), names.strip(claim)
    chars = set(_plain(_FILLER.sub("", text)))
    for part in SPLIT.split(normalize(basis)):
        about = {name for *_, name in names.find(part)}
        if said and about and said not in about:  # 「专业版支持私有化部署，标准版只有云端版」
            continue
        if chars <= set(_plain(names.strip(part))) and bool(_NO.search(text)) == bool(_NO.search(part)):
            return True
    return False


def _quoted(basis: str, facts: list[dict[str, Any]], brand: list[str]) -> tuple[dict[str, Any], str, int, int] | None:
    """依据必须是资料原文。抄漏了前面的否定词，意思就反了，也不算。返回（事实, 统一写法后的原文, 依据的起止位置）。"""
    quote = _plain(basis)
    if len(_pairs(basis, brand)) < 3:
        return None
    for f in facts:
        text = normalize(str(f["fact"]))
        kept = [i for i, c in enumerate(text) if re.match(r"[^\W_]", c)]  # 对照时去掉标点，位置要换算回来
        plain = "".join(text[i] for i in kept)
        at = plain.find(quote)
        if at >= 0 and not re.search(r"[不没未无非]$|没有$", plain[:at]):
            return f, text, kept[at], kept[at + len(quote) - 1] + 1
    return None
