"""从中文里读数值和单位。读不准的一律不读：少读只会判「查不到」，读错会误判「矛盾」。"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2}
_SCALE = {"十": 10, "百": 100, "千": 1000, "万": 10000, "亿": 10 ** 8}

# (写法, 基准单位, 倍数)
_UNITS = [
    ("ml 毫升", "ml", 1), ("l 升", "ml", 1000),
    ("g 克", "g", 1), ("mg 毫克", "g", 0.001), ("kg 千克 公斤", "g", 1000), ("斤", "g", 500),
    ("元 块钱 块 人民币 rmb", "元", 1), ("美元 美金 usd", "美元", 1), ("欧元", "欧元", 1), ("日元", "日元", 1),
    ("港元 港币", "港元", 1), ("英镑", "英镑", 1), ("%", "%", 1),
    ("分钟", "小时", 1 / 60), ("小时", "小时", 1), ("天", "小时", 24), ("周 星期 个星期", "小时", 168),
    ("工作日 个工作日", "工作日", 1), ("个月", "月", 1), ("年", "月", 12),
    ("家", "家", 1), ("个", "个", 1), ("mah 毫安 毫安时", "mah", 1), ("英寸 寸", "英寸", 1), ("w 瓦", "瓦", 1),
    ("mm 毫米", "mm", 1), ("cm 厘米", "mm", 10),
]
# 逐句对照（sentences.py）才认的单位。拆三元组时不认：那边要先知道是哪一项参数，认了也没法比
_MORE_UNITS = [
    ("pa 帕", "帕", 1), ("kpa 千帕", "帕", 1000), ("mpa 兆帕", "帕", 10 ** 6), ("bar 巴", "帕", 10 ** 5), ("分贝 db", "分贝", 1),
    ("秒 秒钟", "小时", 1 / 3600), ("米 m", "mm", 1000), ("公里 千米 km", "mm", 10 ** 6), ("平方米 平米 m2", "平方米", 1), ("吨", "g", 10 ** 6),
    ("v 伏", "伏", 1), ("kw 千瓦", "瓦", 1000), ("wh 瓦时", "瓦时", 1), ("kwh 千瓦时 度电", "瓦时", 1000), ("hz 赫兹", "赫兹", 1), ("khz 千赫", "赫兹", 1000),
    ("lm 流明", "流明", 1), ("nit nits 尼特", "尼特", 1), ("rpm 转 转/分", "转", 1), ("度 摄氏度 °c", "度", 1), ("kcal 千卡 大卡", "千卡", 1),
    ("人 个人 名 位", "人", 1), ("次", "次", 1),
    ("spf", "spf", 1), ("pa级", "pa", 1), ("ipx", "ipx", 1), ("ip", "ip", 1),  # 等级，由 spell_grades 改写成这样
]
GRADES = {"spf", "pa", "ipx", "ip"}
_UNIT = {w: (unit, k) for words, unit, k in _UNITS for w in words.split()}
_MORE = {w: (unit, k) for words, unit, k in _MORE_UNITS for w in words.split()}
BASE_UNITS = {unit for _, unit, _ in _UNITS}
# 后面跟着这些字就不是单位：「元素」「天猫」「升级」「90 年代」
_NOT_BEFORE = {"升": "级高至", "克": "服拉隆制", "元": "素宵旦气", "天": "猫然花际", "周": "年岁边", "年": "代前后初末底",
               "家": "用具居电", "个": "月工星人", "人": "民工造均", "次": "抛日元", "米": "饭粉面线色黄", "度": "过假", "位": "于置", "转": "换化"}


def _unit_pattern(word: str) -> str:
    if word == "块":  # 「3 块面膜」是量词，不是钱
        return r"块(?=$|[,;。!?、/的起左右以到至~-])"
    if word[0].isascii():
        return word + ("(?![a-z+])" if word == "pa" else "(?![a-z])")  # 「SPF50 PA+++」是防晒等级，不是帕
    return word + (f"(?![{_NOT_BEFORE[word]}])" if word in _NOT_BEFORE else "")


# 长的写法先认：「美元」排在「元」前面
def _any_of(units: dict[str, tuple[str, float]]) -> str:
    return "(?:" + "|".join(_unit_pattern(w) for w in sorted(units, key=len, reverse=True)) + ")"


def _num(name: str) -> str:
    return (rf"(?P<{name}>\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿]+)(?P<{name}_m1>[百千万亿])?"
            rf"(?P<{name}_more>[多余几+])?(?P<{name}_m2>[千万亿])?")


def _quantity(unit: str, start: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?<![\d.])(?<!\d )(?<!\d/)(?:(?<![第几数百千万亿])|(?<=数)(?=\d)){_num('a')} ?"
        rf"(?:(?P<ua>{unit})?(?:-|~|—+|–|到|至|(?:和|与)(?=[^,;。]*之间)) ?{_num('b')} ?)?"
        rf"(?P<u>{unit})(?P<tail>多|以上|以下|以内|之内|之间|内|{start}|左右|上下|出头|封顶|都?不到|\+(?!\d))?(?!档|价位|级)")


_ANY_UNIT = _any_of(_UNIT | _MORE)
_QUANTITY = _quantity(_any_of(_UNIT), "起(?![来到始])")
_QUANTITY_MORE = _quantity(_ANY_UNIT, "起(?![来到始售订购批])")  # 「5 人起售」说的就是 5 人
_BEFORE = re.compile(r"(?P<upper>不到|不足|低于|少于|小于|不超过|不高于|至多|最多|最高)$"
                     r"|(?P<lower>超过|超|高于|大于|多于|至少|最少|不低于|不少于|逾|突破)$"
                     r"|(?P<start>最低|低至)$|(?P<approx>大约|大概|大致|约|将近|接近|近|差不多|~)[是为在要]?$")
_YEAR = re.compile(r"(?<![\d.~-])(?<![到至])(?P<y>(?:19|20)\d{2})(?:年(?!代|(?:\d{1,2}月(?:\d{1,2}[日号])?)?[之以]?[前后](?!后|来))(?:\d{1,2}月(?:\d{1,2}[日号])?)?|(?<=[于在:是为]\d{4})(?![\d.年%-]|" + _any_of(_UNIT) + "))")


@dataclass(frozen=True)
class Quantity:
    """已换算到基准单位的数值区间。单个数值时 lo == hi，没说上限或下限时是无穷。"""
    lo: float
    hi: float
    unit: str
    text: str
    start: int
    end: int
    approx: bool = False
    starts_from: bool = False  # 「299 元起」只说了起点


def _cn_number(s: str) -> tuple[float, float] | None:
    """中文数字 → (下限, 上限)。「两三百」是 200 到 300；读不懂返回 None。"""
    if s[0] in "百千万亿":  # 「百元价位」「上千元」是虚指
        return None
    m = re.fullmatch(r"([一二两三四五六七八九])([二两三四五六七八九])([十百千万]*)", s)
    if m:
        a, b, scale = _DIGITS[m[1]], _DIGITS[m[2]], math.prod(_SCALE[c] for c in m[3])
        return (a * scale, b * scale) if b == a + 1 else None
    total = section = digit = 0
    last_scale = 1
    for c in s:
        if c in _DIGITS:
            if digit:
                return None
            digit = _DIGITS[c]
            last_scale = 1 if c in "零〇" else last_scale
        elif c in "万亿":
            total, section, digit = (total + section + digit) * _SCALE[c], 0, 0
            last_scale = _SCALE[c]
        else:
            section += (digit or 1) * _SCALE[c]
            digit, last_scale = 0, _SCALE[c]
    # 「两百五」是 250，「两百零五」是 205
    value = total + section + digit * (last_scale // 10 if digit and last_scale >= 100 else 1)
    return float(value), float(value)


def _value(m: re.Match[str], name: str) -> tuple[float, float] | None:
    """读一个数，返回 (下限, 上限)；「300 多」是 300 到 400。"""
    raw = m[name]
    pair = (float(raw), float(raw)) if raw[0].isdigit() else _cn_number(raw)
    if pair is None:
        return None
    lo, hi = pair
    more = m[f"{name}_more"]
    if more == "+":
        hi = math.inf
    elif more:
        step = 1
        while lo and lo % (step * 10) == 0:
            step *= 10
        hi = lo + step * (1 - 1e-6)
    scale = _SCALE.get(m[f"{name}_m1"] or "", 1) * _SCALE.get(m[f"{name}_m2"] or "", 1)
    return lo * scale, hi * scale


def normalize(text: str) -> str:
    """统一写法：全角转半角、去掉排版符号和多余空格、补全货币写法。全角逗号只用来断句，和千分位逗号分开。"""
    s = unicodedata.normalize("NFKC", (text or "").replace("，", ";")).replace("\n", "。").replace("|", ";")
    s = re.sub(r"(\d) ?G(?=$|\+|[^A-Za-z])", r"\1gb", s).lower()  # 大写的 G 是网络或内存：5G、256G
    s = re.sub(r"\*\*|[#`「」『』《》【】“”\"]", "", s)
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)
    s = re.sub(r"(?<![\d.] )(?<![\d.])\d(?: +\d){2,}(?![\d.]| +\d)", lambda m: re.sub(" ", "", m[0]), s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"(?<![0-9a-z.]) | (?![0-9a-z.])", "", s)
    s = re.sub(r"百分之([\d.]+|[零一二两三四五六七八九十百]+)", _percent, s)
    s = re.sub(r"[〇零一二三四五六七八九]{4}(?=年)", lambda m: "".join(str(_DIGITS[c]) for c in m[0]), s)
    num = r"\d+(?:\.\d+)?"
    for sign, unit in ((r"¥|rmb ?|人民币", "元"), (r"\$", "美元")):
        s = re.sub(rf"(?:{sign}) ?({num}(?: ?[-~到至] ?(?:{sign})? ?{num})?[万千]?)(?![\d.])(?: ?{unit})?", rf"\1{unit}", s)
    s = re.sub(rf"(\d+)块(\d)(?![\d.支片个盒])", r"\1.\2元", s)
    return re.sub(rf"((?:售价|价格|定价|标价)(?:为|是|:|约|仅|才|只要)*{num})(?=$|[,;。!?、()])", r"\1元", s)


def spell_grades(text: str) -> str:
    """「SPF50+、PA+++」「IPX7」写成「50spf以上;3pa级」「7ipx」，后面就能当数值读。text 要先过 normalize。"""
    text = re.sub(r"(?<![a-z\d])(spf|ipx|ip) ?(?:值|指数|系数|[为是:])*(?<!\d)(\d{1,3})(?![\d.]|(?!pa\+)[a-z])(\+?)", lambda m: f"{m[2]}{m[1]}{'以上' * bool(m[3])}", text)
    text = re.sub(r"(?<=\d)(spf|ipx|ip)(以上)?[ /、]*(?=pa\+)", r"\1\2;", text)
    return re.sub(r"(?<![a-z])pa(\++)", lambda m: f"{' ' * text[:m.start()][-1:].isdigit()}{len(m[1])}pa级", text)  # 「防晒乳2 PA++」不能连成 22


def _percent(m: re.Match[str]) -> str:
    pair = (float(m[1]),) if m[1][0].isdigit() else _cn_number(m[1])
    return f"{pair[0]:g}%" if pair else m[0]


def quantities(text: str, more: bool = False) -> list[Quantity]:
    """读出带单位的数值，按位置排序。text 要先过 normalize。more 连 _MORE_UNITS 里的单位一起读。"""
    pattern, units = (_QUANTITY_MORE, _UNIT | _MORE) if more else (_QUANTITY, _UNIT)
    out: list[Quantity] = []
    pos = 0
    while m := pattern.search(text, pos):
        a, (unit, k) = _value(m, "a"), units[m["u"]]
        end, tail = m.end(), m["tail"] or ""
        b = _value(m, "b") if m["b"] else a
        if m["b"] and a and b and not (m["ua"] or m["a_m1"] or m["a_m2"]):
            shared = math.prod(_SCALE[c] for c in re.search("[百千万亿]*$", m["b"] + (m["b_m1"] or "") + (m["b_m2"] or ""))[0])
            if a[1] < b[0] / shared:  # 「5-10 万」是 5 万到 10 万，「100 到 1 万」不是
                a = a[0] * shared, a[1] * shared
        if m["b"] and m["ua"] and units[m["ua"]] != (unit, k):  # 「30ml-299元」是两个数
            (unit, k), b, end, tail = units[m["ua"]], a, m.end("ua"), ""
        pos = end
        indefinite = m["a"] == "一" and unit in ("家", "个", "元", "人", "次") and not m["b"]  # 「一家品牌」「一个系列」
        if (a is None or b is None or a[0] > b[1] or a[1] == 0 or indefinite
                or re.match(r"(?:19|20)\d{2}年", text[m.start("a"):])):  # 2013 年是年份，不是 2013 年之久
            continue
        lo, hi, start = a[0] * k, b[1] * k, m.start("a")
        head = _BEFORE.search(text[:start])
        kind = head.lastgroup if head else ""
        if head:
            start = head.start()
        approx = kind == "approx" or tail in ("左右", "上下", "出头")
        starts_from = kind == "start" or tail == "起"
        if kind == "upper" or tail in ("以下", "以内", "之内", "内", "封顶", "不到", "都不到"):
            lo = -math.inf
        elif kind == "lower" or starts_from or tail in ("以上", "+", "多"):
            hi = math.inf
        out.append(Quantity(lo, hi, unit, text[start:end], start, end, approx, starts_from))
    return out


_TIMES = "(?:[百万亿]|千(?![克米瓦帕卡赫伏]))+"  # 「3 千克」是 3，不是 3000
_ANY_NUMBER = re.compile(rf"(?P<digits>\d+(?:\.\d+)?)(?P<times>{_TIMES}(?:\d+(?:\.\d+)?{_TIMES})*)?|(?P<cn>(?:[零〇一二两三四五六七八九十]|{_TIMES})+)")
_SHARED = re.compile(rf"(\d+(?:\.\d+)?)(?=[-~到至](\d+(?:\.\d+)?)({_TIMES}))")
# 单个中文数字后面跟着单位或这些字才算数量：「三种颜色」「六大功能」；「三文鱼」「四季」不是
_COUNTED = rf"(?:{_ANY_UNIT}|[种款项档层级段组版类代倍折成张颗粒片支瓶盒袋罐包杯条只件套台辆间节场届批座双对]|大(?![小量多部]))"
_VAGUE = re.compile(rf"(?!百度)[几十百千万亿][十百千万亿多余]*{_COUNTED}|数[十百千万亿]|半[年月天个价]|[过一大]半|一倍|翻[倍番]|分之")


def _numbers(text: str, loose: bool) -> set[float | str]:
    """文字里出现的数。单个中文数字常常不是数量，loose 时才全算上。"""
    text = _SHARED.sub(lambda m: m[1] + m[3] if float(m[1]) < float(m[2]) else m[1], normalize(text))  # 「5-10 万」是 5 万到 10 万
    out: set[float | str] = set(re.findall(r"pa\++", text))  # 「PA+++」有几个加号也是数
    for m in _ANY_NUMBER.finditer(text):
        if cn := m["cn"]:
            # 「这两款」是代词
            if loose or len(cn) > 1 or cn != "一" and re.match(_COUNTED, text[m.end():]) and not text[:m.start()].endswith(("这", "那")):
                out |= set(_cn_number(cn) or ())
            continue
        parts = re.findall(rf"(\d+(?:\.\d+)?)({_TIMES})", m[0])  # 「1 万 5 千」「1.2 千万」
        out.add(round(sum(float(n) * math.prod(_SCALE[c] for c in k) for n, k in parts), 6) if parts else float(m["digits"]))
    return out


def same_numbers_text(a: str, b: str) -> bool:
    """a 里的数字，换算成同一种写法后 b 里都有：「三十家」和「30 家」、「1.5 万」和「15000」一样。b 可以多出别的数字。只换数字，不换单位。"""
    return _numbers(a, loose=False) <= _numbers(b, loose=True)


def has_number(text: str) -> bool:
    """说到了数量，中文数字和「上百家」「半年」这种大概的也算。"""
    text = normalize(text)
    return bool(_numbers(text, loose=False) or _VAGUE.search(text) or quantities(text, more=True))


def years(text: str) -> list[Quantity]:
    """读出年份。「13 年」「90 年代」「2015 年之前」和一段年份都不算。"""
    if re.search(r"\d{4}年?[-~到至]\d{4}", text):
        return []
    return [Quantity(float(m["y"]), float(m["y"]), "年份", m[0], m.start(), m.end(),
                     approx=bool(re.search(r"约$|前后$", text[:m.start()]) or text[m.end():].startswith(("左右", "前后"))))
            for m in _YEAR.finditer(text)]


def compare(claim: Quantity, fact: Quantity) -> str:
    """同一单位的两个数值：same 相符、different 不符、unsure 拿不准。只有明显对不上才算不符。"""
    gap = max(claim.lo - fact.hi, fact.lo - claim.hi, 0.0)
    size = min((abs(x) for x in (claim.lo, claim.hi, fact.lo, fact.hi) if math.isfinite(x) and x), default=1.0)
    if claim.unit in GRADES:  # 没有约数，差一级就是不同；「SPF50+」和「SPF50」说不准
        return "same" if (claim.lo, claim.hi) == (fact.lo, fact.hi) else "different" if gap else "unsure"
    if claim.unit == "年份":
        return "same" if gap == 0 else "unsure" if claim.approx or fact.approx else "different"
    if gap > size * 1e-6:
        if claim.approx or fact.approx:
            bounded = all(map(math.isfinite, (claim.lo, claim.hi, fact.lo, fact.hi)))  # 「低于 50」对「约 55」，不能算相符
            return "same" if gap <= size * 0.1 and bounded else "unsure" if gap <= size * 0.3 else "different"
        return "unsure" if gap <= size * 0.02 else "different"  # 差 2% 以内多半是四舍五入
    if claim.starts_from or fact.starts_from:
        return "same" if math.isclose(claim.lo, fact.lo) else "unsure"
    if not math.isfinite(claim.hi - fact.lo) and not math.isfinite(fact.hi - claim.lo):  # 都只说了上限，或者都只说了下限：「50 以上」不是「30 以上」
        return "same" if math.isclose(*((claim.lo, fact.lo) if claim.hi == math.inf else (claim.hi, fact.hi))) else "unsure"
    if claim.lo <= fact.lo and fact.hi <= claim.hi:
        return "same"
    inside = fact.lo <= claim.lo and claim.hi <= fact.hi
    return "same" if inside and math.isfinite(fact.lo) and math.isfinite(fact.hi) else "unsure"
