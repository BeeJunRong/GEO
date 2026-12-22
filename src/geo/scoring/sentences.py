"""逐句对照：不认识的行业、不认识的参数，也能和资料比。

不靠行业词表。说法和资料都断成分句，去掉品牌名、虚词和「有、支持」这类动词，数字单独拿出来，
剩下的字完全一样，说的才是一回事：再看数字、肯定否定一不一样。
多一个字、少一个字，都可能是另一款、另一种情况，所以不比。改这里时要守住这一点：能去掉的只有不改变意思的字。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

from .quantities import GRADES, Quantity, compare, normalize, quantities, spell_grades

SPLIT = re.compile(r"[,;。!?]|(?<!不)但是?|不过|然而|而且|并且|同时|此外|另外|而(?=[不未无含])|也(?=不含|没有|未|含)")
# 传闻、假设、将来、过去、比较、涨跌：说的不是现在的确定事实，整句不比
UNSURE = re.compile(
    r"可能|也许|或许|大概率|疑似|据说|听说|据传|网传|传闻|传言|谣|以为|误认|误传|如果|假如|若|是否|会不会|有没有|能否|吗|否认|"
    r"预计|计划|即将|将(?!近)|未来|建议(?!零售|售价|价)|希望|应该|曾|以前|过去|此前|当时|当年|原先|早期|"
    r"不是不|不是没|不是无|并非不|并非没|并非无|(?<![价占对无])比(?![如例较利重值])|相较|[降涨调]到|[降涨]至|不等于")
PAST = re.compile(r"曾|以前|过去|此前|之前|当时|当年|原先|早期|(?:上市|发布|首发)时")
PROMOTED = r"活动价|促销价|到手价?|券后价?|折后价?|优惠后|优惠价|秒杀价?|直播间?价?|特价|会员价|团购价|大促|双11|双十一"
# 单独成句、管着旁边那句话的条件
WHEN = r"(?:时|后|(?:情况|条件|模式|状态|环境|场景)下)$"
LIMIT = re.compile(rf"{PROMOTED}|限时|促销|^(?:仅限|按|会员|最[低大高]|建议|计划)|{WHEN}|(?:计算|除外|为准|而定)$|^(?:大货|样品|现货|预售|定制)款?$|"
                   r"^不?含(?:\S*盒|包装|电池|配件|税|运费)$")
NEEDS = re.compile(r"^(?:只是)?(?:需|须|必须|要(?!求)|得(?=[另加先])|前提|除非|仅限|只限)")  # 「支持传真，但需要加装模块」
CHARGING = re.compile(r"充电?\d+(?:分钟|min)")  # 「充电 10 分钟，续航 2 小时」

_BESIDE = re.compile(r"用|使用|开启|关闭|不?[含带]")  # 「噪音 48 分贝，使用静音刷头」：像条件，也像另一项
_FLAT = re.compile(r"支持|是|不|没|无")  # 这样的一句没有引出别的东西
_OWNS = re.compile(r"有|配|带|附|搭载|内置")
_PART = re.compile(r"[壳身座构质料胆屏池口芯盖体层板架面件款版型]$")  # 「K1 是塑料外壳」：外壳是零件，不是类别
NOT_ONLY = re.compile(r"不[仅只但光单止]")
_AND = re.compile(r"、|和|以及|及|与|或")
_YEAR = r"(?:19|20)\d{2}年(?:\d{1,2}月)?"
_MODE = re.compile(r"^(?!支持|具有|具备|有|没有|不|自带).*(?:模式|状态|环境|场景|条件)[下时中]?$")
_NEG = r"并不是|并非|不是|没有|无法|并不|并未|尚未|暂未|暂不|没|未|不(?![用锈仅只但光单止少足到低高超])"
CAN = r"可以|能够|(?<![智功性节职产才])能(?![量源耗力效级])|(?<![协社])会(?![员议计])|可(?![乐可口靠爱能见])"
_ADD = r"添加|加入|(?<![添增附更参])加(?![湿热工盟厚大强速油固密急减])"
_HAVE = (r"具有|具备|拥有|带有|装有|配有|设有|含有|配备|搭载|自带|内置|使用|采用|通过|(?<![所自专公私])有(?![机线氧刷叶绳声害色效利助])|"
         r"(?<![包隐])含(?![量税])|(?<![专使采通适商家费信作常耐实试启利引运应享服食药军民])用(?![户途品电水料量法来于时])")
_PLAIN = r"支持|提供|包括|包含|是|(?<![因作以成认称分])为(?![了主止什何])|属于"
_DO = rf"{CAN}|{_ADD}|{_HAVE}|{_PLAIN}|了|过"
_VERB = re.compile(rf"(?:[都均还也又并]|已经?|目前|现在)*(?:(?P<neg>{_NEG})(?:{_DO})*|(?:{CAN}|{_ADD}|{_HAVE}|{_PLAIN})(?:{_DO})*)")
_START = re.compile(r"适合|适用|每|从|在(?!线|售|家|意)|做(?![工法])|售价|定价|位于|来自|面向|专为|针对|主打|专注")  # 不去掉，但说明前面是主体
_OTHER = r"[a-z]+\d|[\u4e00-\u9fff]{1,4}(?:[版款型]|系列)"  # 开头说到另一款了
_LOOSE = re.compile(r"单次|连续")  # 资料说得更细：数字一样算对得上，数字不同可能是别的算法
# 参数名常见的最后一个字。看不出主体到哪里为止时，靠它确认数字前面是参数名，而不是商品名：「数据线 2 米」是另一个规格
_MEASURE = re.compile(r"[量度力率期数距速压幅值音]$|时长|时间|质保|保修|续航|噪声|寿命|起[售订购批]")
_GRADE_WORDS = {**dict.fromkeys(("spf", "pa"), "防晒(?:系数|值|倍数|能力|力|等级)?$"), **dict.fromkeys(("ipx", "ip"), "(?:防[水尘护汗]|等级|级别|级|能力|性能)+$")}  # 单位已经说明了
_TITLE_NOTE = re.compile(r"(?:价格|规格|参数|配置)+表?$|(?:分为?|有)[两三四五六\d][个种档级挡]$|如下$|分别$")
# 品类词后面再跟这些字，是另一种东西：「精华露」不是「精华」。「水润」「乳木果油」「膏体」不是
FORM = (r"(?:露(?![出营])|乳(?![化糖胶白木液])|膏(?!体)|液(?![体晶态压位])|霜(?!体)|皂(?!基)|泥(?!沙)|水(?![压箱泵管路垢杯壶槽质分润温量位光嫩感亮解洗杨乳油果])|"
        r"油(?![脂性皮耗烟污润橄箱路门])|粉(?![色尘质红刺碎]))")
_CODE = r"[a-z]*\d+[a-z]*(?: [a-z]+\d*)*"  # 「s3」「s3 pro」
_MODEL = r"[\u4e00-\u9fff]{0,6}?" + _CODE    # 「云顶 2」
_CALLED = r"({model})\s*((?:(?![版款装套代型的配底座件间等是])[\u4e00-\u9fff]){{0,6}}(?:{kind}))"


def is_past(text: str, year: int) -> bool:
    """说的是以前：写着「此前」，或者写的是今年以前的年份。"""
    return bool(PAST.search(text)) or any(int(y[:4]) < year for y in re.findall(_YEAR, text))


@dataclass(frozen=True)
class Words:
    """一个品牌的写法，和资料里已经写明的产品名、产品类别（kind 是正则）。"""
    brand: tuple[str, ...]
    names: tuple[str, ...] = ()
    kind: str = "$^"
    called: tuple[tuple[str, str], ...] = ()  # 资料里（型号，后面跟着的类别）


@dataclass(frozen=True)
class Point:
    """一个分句说的一件事。"""
    text: str
    head: str | None = None        # 说的是谁；空串是品牌本身，None 是看不出
    label: str = ""                # 哪方面
    negative: bool = False
    verb: str = ""                 # add、can、have、is
    number: Quantity | None = None
    tail: str = ""                 # 数字后面的话
    named: bool = False            # 确定 label 是参数名，不是商品名
    past: bool = False
    limited: bool = False          # 旁边还有条件
    trailed: bool = False          # 后面跟着的可能是条件，也可能是另一项：「水压 9 帕，不锈钢锅体」

    @property
    def about(self) -> list[str]:
        return re.findall(r"[a-z\d.]+|.", (self.head or "") + self.label)


def learn(facts: list[dict[str, Any]], brand: list[str], nouns: set[str]) -> Words:
    """产品名和类别从资料自己写的里学：产品清单有「竹溪单人舱」，「岚屿 2 双人舱」就是岚屿 2，不是它的配件。

    「K1、K2 等咖啡机」「沐野是咖啡机品牌」，或者几个型号后面都写着咖啡机，也算。
    只见过「K1 底座：重量 1 千克」的，不知道底座是不是另一样东西，不算。
    """
    names = {_drop_brand(normalize(str(p)), brand) for f in facts for p in f.get("products") or []} - {""}
    listed = "|".join([r"[a-z]+\d[a-z\d ]*", *map(re.escape, names)])
    said, titles = {n for n in names if len(n) > 3}, {}  # 清单里单独一个「滚刷」，多半是配件
    for f in facts:
        text = _drop_brand(normalize(str(f.get("fact") or "")), brand)
        for m in re.finditer(rf"(?:(?:{listed})等|^[^,;。的]{{0,8}}是)([^,;。(]{{2,20}}?)(?:品牌|牌子|公司)?(?=[,;。(]|$)", text):
            said |= {x for x in _AND.split(m[1]) if not _PART.search(x)}
        for m in re.finditer(rf"(?:^|。)({_MODEL})([\u4e00-\u9fff]{{2,6}}):", text):
            titles.setdefault(m[1], set()).add(m[2][-2:])
    single = [next(iter(t)) for t in titles.values() if len(t) == 1]
    kinds = {n[-2:] for n in said if re.search(r"[\u4e00-\u9fff]{2}(?<![盒装])$", n)} | {t for t in single if single.count(t) > 1}
    kind = "|".join(sorted(kinds | nouns, key=len, reverse=True)) or "$^"
    texts = [*names, *(_drop_brand(normalize(str(f.get("fact") or "")), brand) for f in facts)]
    called = {(m[1], m[2]) for t in texts for m in re.finditer(_CALLED.format(model=_CODE, kind=kind), t)}
    return Words(tuple(brand), tuple(sorted(names, key=len, reverse=True)), kind, tuple(called))


def _drop_brand(text: str, brand: list[str] | tuple[str, ...], instead: str = "") -> str:
    names = "|".join(re.escape(w) for w in sorted(brand, key=len, reverse=True) if w)
    return re.sub(rf"(?:{names})+(?:\([a-z .&'-]+\))?", instead, text) if names else text


# ---------------------------------------------------------------- 读
def _clean(text: str, unit: str | None = None) -> str:
    """去掉不改变意思的字。带数字的，再去掉单位已经说明了的词：「重量 4 千克」就是「重 4 千克」。"""
    s = re.sub(r"[\s·、:/()'~-]|的|了|目前|现在|官方|指数|工作(?=噪)", "", text)
    if unit is None:
        return re.sub(r"(?:功能|功效|效果|能力|作用|性能)$", "", s)
    s = s.replace("保质期", "保鲜")  # 前后两截可以对调，别和「质保」混了
    s = re.sub(r"一(?=[\u4e00-\u9fff]$)", "每", s)  # 「一罐 85g」就是「每罐 85g」
    s = re.sub(r"重量|净重", "重", re.sub(r"容量|时长|时间|数量|期|[高可]?达到?|[为是有约在]", "", s))
    return re.sub({"%": r"含量|占比?|比例|浓度", "元": r"售价|价格|定价|标价|卖价?", "人": "人数|门槛", **_GRADE_WORDS}.get(unit, "$^"), "", s)


def drop_kind(s: str, words: Words) -> str:
    """「s3 扫拖机器人」就是「s3」；「s3 旅行版」「s3 底座」不是。

    资料给这个型号写过类别的，要和那个一样，或者是它的后半截（「s3 推车」和「s3 婴儿推车」）：「s3 滚刷」「s3 商用咖啡机」是别的东西。
    """
    m = re.match(_CALLED.format(model=_MODEL, kind=words.kind), s)
    if not m:
        return s
    called = [k for code, k in words.called if m[1].endswith(code)]
    full = max(called, key=len, default=m[2] if re.fullmatch(words.kind, m[2]) else "")
    same = full.endswith(m[2]) and all(map(full.endswith, called))
    return m[1] + s[m.end():] if same else s


class _Reader:
    """从前往后读一段话，记着没写主体的分句说的是谁。"""

    def __init__(self, words: Words, year: int, fact: bool) -> None:
        self.words, self.year, self.fact = words, year, fact
        self.head: str | None = ""
        self.drift = False      # 中间说到别的东西了，后面没写主体的就不知道在说谁

    def sentence(self, text: str, opening: bool) -> list[Point]:
        clauses = [_drop_brand(c, self.words.brand, "@") for c in SPLIT.split(text) if re.search(r"\w", c)]
        limited = any((LIMIT.search(c) or _MODE.search(c)) and not quantities(c, more=True) for c in clauses)
        # 「冬季，沐野 K1 续航 5 小时」「2027 年起，沐野……」：品牌名前面单独一句，多半是条件
        limited |= any(c.startswith("@") for c in clauses[1:]) and not re.match(r"@|[a-z]+\d", clauses[0]) and not clauses[0].startswith(self.words.names)
        self.drift = old = titled = loose = False
        out: list[Point] = []
        for i, own in enumerate(clauses):
            starts = own.startswith("@") or opening and not i or not titled and self._new_subject(own)
            own = own.removeprefix("@").strip()
            if starts:
                self.head, self.drift, loose = "", False, False
            if m := re.match(r"([^:]+):(?=\D)(.+)", own):  # 「K1 咖啡机：水压 9 帕，……」
                title = _TITLE_NOTE.sub("", re.sub(r"(?<=.)是.+", "", m[1]))  # 「K1 是半自动咖啡机：」
                if y := re.search(_YEAR, title):  # 「2025 年价格：」
                    old, title = int(y[0][:4]) < self.year, title.replace(y[0], "")
                self.head, own, starts, titled = _clean(drop_kind((self.head or "") + title, self.words)), m[2], False, True
            got = self._clause(own, starts)
            if out and not starts and (NEEDS.search(own) or out[-1].number and self._trails(own, out[-1].number.unit)):
                out[-1] = replace(out[-1], trailed=True)
            out += [replace(p, past=p.past or old, limited=limited or loose and bool(p.number) and not _own_subject(own)) for p in got]
            # 「K1 配有充电盒，重 42 克」「K1 可以折叠，宽 30 厘米」：后面的数字说的不一定是 K1。写成「K1：……，……」的才算
            loose |= not titled and not _FLAT.search(own) and (not re.search(r"(?<![a-z\d])\d", own) or bool(_OWNS.search(own)))
        return out

    def _trails(self, clause: str, unit: str) -> bool:
        return not re.search(r"\d(?!\d*年)", clause) and (not _VERB.search(clause) or unit != "%" and bool(_BESIDE.match(clause)))

    def _new_subject(self, clause: str) -> bool:
        """「标准版 18 元，专业版 35 元」「S3 续航 3 小时，S2 续航 2 小时」：后一句换了主体。"""
        if re.match(r"[a-z]+\d", clause) or clause.startswith(self.words.names):
            return True
        edge = _START.search(clause) or _VERB.search(clause)
        return bool(self.head and edge and clause[:edge.start()][-1:] == self.head[-1])

    def _name(self, clause: str, end: int) -> str | None:
        """没有动词、没有冒号时，开头哪一段是产品名：清单里有的、带型号的。end 是第一个数值的位置。"""
        listed = "|".join(map(re.escape, self.words.names)) or "$^"
        # 「团队版海外版」「K1 第二代」是另一款
        clause = clause[:end] if re.match(r"\d+(?:spf|ipx?)", clause[end:]) else clause  # 「防晒乳 50spf」：型号的写法也像这样
        found = re.match(rf"(?:(?:{listed}){FORM}?|{_MODEL}|\D*?(?:{self.words.kind})+{FORM}?)(?:[\u4e00-\u9fff ]{{0,6}}?[版款型代])?", clause)
        return found[0] if found and found.end() <= end else None

    def _clause(self, clause: str, starts: bool) -> list[Point]:
        unread = [Point(clause, label=_clean(clause.replace(q.text, ""), q.unit), number=q) for q in quantities(clause, more=True)] or [Point(clause)]
        note = re.search(rf"\([^()]*(?:{PAST.pattern})[^()]*\)", clause)  # 「质保 3 年（2025 年以前为 2 年）」
        clause = clause.replace(note[0], "") if note else clause
        past = is_past(clause, self.year) and bool(PAST.search(clause) or quantities(clause, more=True))  # 「2017 年上线」的年份不是条件
        if UNSURE.search(clause) and not past or NOT_ONLY.search(clause) or past and not self.fact:
            self.head, self.drift = None if starts else self.head, True
            return [replace(p, past=past) for p in unread]
        clause = _tidy(clause, self.fact, past)
        if not clause:
            return []

        found, verb, edge = quantities(clause, more=True), _VERB.search(clause), _START.search(clause)
        lead, rest = (_lead(clause[:verb.start()]), clause[verb.end():]) if verb else ("", clause)
        base = self.head
        if starts:
            first = found[0].start if found else len(clause)
            stop = min((m.start() for m in (verb, edge) if m), default=len(clause) + 1)
            name = _lead(clause[:stop]) if stop <= first else self._name(clause, first)
            base, self.head = "", None if name is None else _clean(drop_kind(name, self.words))
            # 「团队版的配件 10 件起订，每件 36 元」：后一句说的多半是配件
            part = re.match(r"的(.*?)[为是有约]?$", clause[len(name or ""):first]) if found else None
            self.drift = bool(part) and not _MEASURE.search(part[1])
        elif lead or re.match(_OTHER, clause) or _own_subject(clause):
            self.drift = True  # 「总部在杭州，工厂在宁波，占地 3 万平方米」
        elif self.drift:
            return unread
        if base is None:
            return unread

        parts = _AND.split(rest) if verb or len(found) > 1 else [rest]
        out: list[Point] = []
        for i, part in enumerate(parts):
            if quantities(part, more=True):
                who = self.head if starts and i and not verb and not self._new_subject(part) else base  # 「K1 噪音 62 分贝、水压 9 帕」：后一项说的还是 K1
                out += unread if who is None else self._number(clause, who, lead, part, bool(verb and verb["neg"]), note, past)
                continue
            # 「支持导出 PDF 和 Excel」也支持导出 Excel。只认外文名：「有室内健身房和泳池」，泳池不一定在室内
            shared = re.match(r"[\u4e00-\u9fff]+(?=[a-z])", parts[0]) if self.fact and i and re.match("[a-z]", part) else None
            out += [self._words(clause, self._full(base, lead), p, verb, past) for p in (part, *([shared[0] + part] if shared else []))]
        return out

    def _full(self, base: str, text: str, unit: str | None = None) -> str:
        return _clean(base + text if base else drop_kind(text, self.words), unit)  # base 里的类别已经去掉了

    def _words(self, clause: str, before: str, part: str, verb: re.Match[str] | None, past: bool) -> Point:
        label = _clean(part)
        if not label or not verb and self.head is None:
            return Point(clause)
        said = verb[0] if verb else ""
        kind = ("" if re.search(r"支持|提供", said) or re.search(r"(?:功能|能力)$", part)
                else next((k for k, rx in (("add", _ADD), ("can", CAN), ("have", _HAVE), ("is", "是")) if re.search(rx, said)), ""))
        return Point(clause, before, label, bool(verb and verb["neg"]), kind, past=past)

    def _number(self, clause: str, base: str, lead: str, part: str, negative: bool, note: re.Match[str] | None, past: bool) -> list[Point]:
        numbers = quantities(part, more=True)
        q, before = numbers[0], base + lead + part[:numbers[0].start]
        if re.search(r"约[为是有在]+$", clause[:clause.find(q.text)]):  # 「噪音约为 55 分贝」：「为」当动词拿走了，数字前面看不到「约」
            q = replace(q, approx=True)
        if len(numbers) > 1 or negative:
            return [Point(clause, number=n) for n in numbers]
        tail = _clean(part[q.end:], q.unit)
        full, head = self._full(base, before.removeprefix(base), q.unit), _clean(self.head or "", q.unit)
        label = full.removeprefix(head) + tail
        named = q.unit in GRADES or bool(label) and not re.search(r"[到至]\s*$", before) and (self.head is not None or "的" in before) or bool(_MEASURE.search(_clean(before)) or _MEASURE.match(tail))
        point = Point(clause, head if full.startswith(head) else "", label, number=q, tail=tail, named=named, past=past)
        old = quantities(note[0], more=True) if note else []
        return [point, *(replace(point, number=n, past=True) for n in old[-1:])]


def is_predicate(text: str) -> bool:
    """「支持…」「没有…」「适合…」：前面的主体到这里为止。"""
    return bool(_VERB.match(text) or _START.match(text))


def _own_subject(clause: str) -> bool:
    """「泳池每天开放 10 小时」「工厂在宁波」：开头自己写了说的是谁。"""
    edge, verb = _START.search(clause), _VERB.search(clause)
    return bool(edge and edge.start() and not re.search(r"\d", clause[:edge.start()]) and not (verb and verb.start() < edge.start()))


def _lead(text: str) -> str:
    """动词前面那一段。「配料里」只是引出后面的话。"""
    return re.sub(r"(?:配料|成分|配方|原料)表?[中里]?$", "", text)


def _tidy(clause: str, fact: bool, past: bool) -> str:
    if past:
        clause = re.sub(rf"(?:{_YEAR})?(?:{PAST.pattern})?(?:购买|上市)?(?:时|的)?", "", clause)
    if fact:  # 资料说「只有云端版」「全部帐篷」，说法说「有云端版」「帐篷」，对得上；反过来不行。「不支持全部退款」是能退一部分
        clause = re.sub(r"只(?!\d)|仅(?!\d)" + ("" if re.search(_NEG, clause) else "|全部|所有|全系列?|全线"), "", clause)
    clause = re.sub(r"(?:只有|仅有|只要|只需|仅需|仅仅|仅|只|才)(?=\d)", lambda m: " " if clause[m.start() - 1:m.start()].isdigit() else "", clause)  # 「2.0 只有 3 千克」不能连成 2.03
    return re.sub(r"^(.*)的([^的是为]+)[是为]([^的\d]+)的$", r"\1\3\2", clause)  # 「锅体是不锈钢的」就是「不锈钢锅体」


def read(text: str, words: Words, year: int, fact: bool = False) -> list[Point]:
    """断句，每个分句读成一到几件事。读不懂的也留一条，head 是 None。"""
    text = spell_grades(normalize(text))
    reader = _Reader(words, year, fact)
    out = [p for i, s in enumerate(re.split(r"[。!?]", text)) for p in reader.sentence(s, not i)]
    return [replace(p, limited=True) for p in out] if CHARGING.search(text) else out


# ---------------------------------------------------------------- 比
def _exact(q: Quantity) -> bool:
    return not q.approx and not q.starts_from and (q.lo == q.hi or q.unit in GRADES and q.lo > 0)  # 「SPF50+」也是确定的一级


def _equal(c: Quantity | None, f: Quantity | None) -> bool:
    """资料写「20 到 30 人」，说法说「25 人」，不算对得上。"""
    return (bool(c and f) and c.unit == f.unit and compare(c, f) == "same"
            and (f.lo == f.hi or round(c.lo, 6) <= round(f.lo, 6) and round(f.hi, 6) <= round(c.hi, 6)))


def _alike(a: Point, b: Point) -> bool:
    """说的是同一项。带数字的，前后两截可以对调：「静音档噪音」就是「噪音：静音档」；「上海到北京」不是「北京到上海」。"""
    if a.number and b.number and a.number.unit != b.number.unit and {a.number.unit, b.number.unit} & GRADES:  # 「SPF50、PA+++」是两项
        return False
    x, y = a.about, b.about
    while x and y and x[0] == y[0]:
        x, y = x[1:], y[1:]
    return bool(a.number) == bool(b.number) and (x == y or bool(a.number) and any(x[i:] + x[:i] == y for i in range(len(x))))


_APART = ({"can", "have"}, {"is", "have"})  # 「能录像」和「有录像」、「是医院」和「有医院」不是一回事


def _same(c: Point, f: Point) -> bool:
    """资料里就是这么说的。"""
    if c.number:
        return (_alike(c, f) or _alike(c, replace(f, label=_LOOSE.sub("", f.label)))) and _equal(c.number, f.number)
    # 没有添加，不等于不含
    return _alike(c, f) and c.negative == f.negative and {c.verb, f.verb} not in _APART and not (c.negative and f.verb == "add" != c.verb)


def _opposite(c: Point, f: Point) -> bool:
    """说的是同一件事，结论相反。"""
    if not _alike(c, f):
        return False
    if c.number:
        # 数字都在中间时，可能是两种规格：「有 4 人帐」「有 2 人帐」
        apart = not c.tail or not f.tail or c.tail == f.tail and (c.number.unit in ("家", "次") or bool(_MEASURE.match(c.tail)))
        return (apart and f.named and not (c.trailed or f.trailed) and c.number.unit == f.number.unit and _exact(c.number) and _exact(f.number)
                and compare(c.number, f.number) == "different")
    no, yes = (c, f) if c.negative else (f, c)
    return no.negative and not yes.negative and not yes.trailed and {c.verb, f.verb} not in _APART and not no.verb == "add" != yes.verb


def _elsewhere(c: Point, f: Point, g: Point, beside: bool) -> bool:
    """说法里的数，资料别处也有，而且可能说的就是那一项：「续航 8 小时，配合充电盒 30 小时」。beside 是和 f 在同一条资料里。"""
    if g.past or not g.number or g.number.unit != c.number.unit:
        return False
    if g.head == f.head and g.label != f.label and g.label.endswith(f.label):  # 资料还分了情况，说法没说是哪种：「待机噪音 30 分贝」
        return True
    if not _equal(c.number, g.number):
        return False
    if g.head not in (None, f.head):  # 「T1 重 42 克」说的可能是「T1 充电盒」，「课程 60 分钟」可能是「暑期班课程」；「T1 Pro」的就是记混了
        return bool(f.head and re.match(rf"{re.escape(f.head)}[\u4e00-\u9fff]|.+{re.escape(f.head)}$", g.head)) and g.label == f.label
    if g.label and (f.label in g.label or g.label in f.label):
        return beside or g.head is not None
    return beside and (not g.label or g.number.unit != "%" and g.label[-1] != f.label[-1:])


def _borrowed(c: Point, f: Point, g: Point) -> bool:
    """说法说的，其实是另一款产品或另一个品牌的。"""
    if g.head is None or (g.head, g.label) == (f.head, f.label) or not g.label or not (g.label in f.label or f.label in g.label):
        return False
    return _equal(c.number, g.number) if c.number else not g.number and g.negative == c.negative


def judge(claim: str, facts: list[tuple[dict[str, Any], list[str]]], others: list[tuple[str, str]], words: Words,
          year: int, price: bool) -> tuple[str, dict[str, Any], str | None] | None:
    """(结论, 依据, 错误类型)；说不准返回 None。

    facts 是（事实, 原文）；others 是（别的品牌, 原文），只用来看错在哪。price 是只看价格，还是只看价格以外的。
    """
    ours = [] if "?" in normalize(claim) else read(claim, words, year)
    if not ours or any(p.head is None or p.limited for p in ours):
        return None
    ours = [p for p in ours if price == bool(p.number and p.number.unit == "元")] or ours
    read_all = [(f, p) for f, texts in facts for t in texts for p in read(t, words, year, fact=True)]
    known = [(f, p) for f, p in read_all if p.head is not None and not p.past]
    basis = wrong = None
    for c in ours:
        # 说法里写明是以前的（「质保 3 年（2025 年以前为 2 年）」），和资料里以前的比，对不上也不算错
        if hit := next((f for f, p in read_all if p.head is not None and p.past == c.past and not p.limited and _same(c, p)), None):
            basis = basis or hit
            continue
        if c.past:
            return None
        about = [(f, p) for f, p in known if _alike(p, c)]
        if (not about or any(p.limited or not _opposite(c, p) for _, p in about) or len({p.number and p.number.lo for _, p in about}) > 1
                or price != bool(c.number and c.number.unit == "元")):
            return None
        f, p = about[0]
        if any(g.past and _alike(g, c) and _equal(c.number, g.number) for _, g in read_all):
            error = "outdated"
        elif c.number and any(_elsewhere(c, p, g, other is f) for other, g in read_all if g is not p):
            return None
        else:
            rest = [g for _, g in known] + [g for name, t in others for g in read(t, Words((name,)), year, fact=True)]
            error = "confusion" if any(_borrowed(c, p, g) for g in rest) else "factual"
        wrong = wrong or (f, error)
    return ("contradicted", *wrong) if wrong else ("supported", basis, None)
