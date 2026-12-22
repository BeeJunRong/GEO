"""认产品：说法里的叫法，对到资料里写明的产品名上。

回答常写简称（「冻干双拼」），或者在名字后面直接写部位（「S3 机身前面」），资料写的是全名（「冻干双拼猫粮」「S3 扫拖机器人」）。
认错了就会拿别的产品的资料判矛盾，所以拿不准一律当不认识：剩下的字像型号、版本的（「S3 Pro」「冻干双拼二代」），
只剩一个泛称的（「猫粮」），同时对得上两个产品的，还说到别的产品的，都不认。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from typing import Any

from . import sentences
from .quantities import normalize, quantities, years
from .sentences import FORM, Words

_TIER = "pro|max|plus|lite|ultra|mini|air|se"
# 名字后面跟着这些，说的是另一款：「S3 Pro」「S3+」「冻干双拼二代」「S3（升级版）」「S3 旅行版」
_ANOTHER = re.compile(rf"{FORM}|" r"[ ·(]*(?:[a-z+/*~-]|[新老旧]款)|·[^\W\d_]|[的 ·(]*(?:第?[一二三四五六七八九十\d]+代|[上下前后初]一?代|仿品|山寨|以外|之外|除外|"
                      r"[大中小]号|样[品机]|展示[品机]|二手|翻新|试用装|"
                      r"(?:[商家车通]用|[有无][线绳糖香]|不锈钢)?[^\W\da-z_有是为在用不没无和与及可能会支含]{0,6}?(?:版(?!面|本(?!身))|(?<!付)款|型(?!号)|装(?![有了在载备配上])|系列|套装|套盒|礼盒|组合|小样|联名|限定|"
                      r"平替|替代|竞品|对手|兄弟|姐妹|配件|周边))")
# 名字前面跟着这些，也是另一款
_ANOTHER_BEFORE = re.compile(r"(?:[新老旧]|上一|下一|升级|迷你|早期|初代|[一二三四五六七八九十\d]代)[\u4e00-\u9fff]?款?的?$|(?:和|与|跟)[^,;。@]{0,8}(?:同款|类似)的?$|"
                             r"(?:停产|定制|二手|翻新|山寨|仿|样[品机]|除了?)的?$|(?<![这该此本一两几])[版款型]的?$")
_PARTICLE = re.compile(r"(?:[^\u4e00-\u9fffa-z\d]|[的和与及或是有做卖用给为买选在对把让款涂吃喝含比如])$")
# 描述用的词，单独拿出来看不出是产品：「保湿面霜」不能简称「保湿」
_PLAIN = re.compile("(?:" + "|".join(
    """保湿 补水 美白 修护 舒缓 清爽 滋润 控油 防晒 抗皱 紧致 提亮 祛痘 净透 温和 柔雾 哑光 持妆 防水 防滑 防风 保暖 无线 有线 蓝牙 降噪 智能 电动 手动 便携 折叠 迷你
    家用 商用 车载 户外 旅行 室内 儿童 婴儿 宝宝 女士 男士 老人 学生 孕妇 幼猫 成猫 幼犬 成犬 全价 冻干 原味 无糖 低脂 低糖 有机 天然 新鲜 鲜榨 经典 基础 标准 高级 高端 专业
    入门 旗舰 轻薄 轻量 超轻 加厚 大号 中号 小号 春季 夏季 秋季 冬季 四季 日常 每日 单人 双人 多人 家庭 自动 高清 高速 快充 空气 电热""".split()) + ")+")
# 还说到了别的产品：比较、替代
VERSUS = re.compile(r"(?<![价占对无])比(?![如例利重值])|相比|相较|不如|优于|胜过|好于|高于|低于|超过|媲美|类似|好像|像是|同款|平替|替代|代替|替换|换成|改用|竞品|对手|别家|其他品牌|"
                     r"倍|一样|相同|同样|区别|不同于|相当")
_LEAD_IN = r"(?:的|家的?|旗下的?|这款|该款?|此款|正品)*"
# 名字前面除了介绍品牌的话，只能是「谁用」：「有湿疹的人坚持使用甲面霜」
_USERS = r"(?:[^,;。@]{0,12}(?:的人|人群|用户|朋友|宝宝|孩子|小猫|猫咪|肌肤?))?(?:坚持|长期|每天|天天|平时|可以|能|适合|放心|直接|先)*(?:使用|用|涂|擦|吃|喝|喂|穿|戴|坐|买|选)"
_HOW = re.compile(r"长期|坚持|每天|每日|天天|经常|日常|平时|连续|单次|直接|一直|全程|本身|整体|其实|主要|[也都还就很更]|非常|比较|特别")
_NEXT = re.compile(r"[的和与跟或\W\d]")
_SERVICE = re.compile(r"整机|享[受有]|免费|质保|保修|包修|发货|出货|起[售订]|退货|退换|(?:付款|下单|拍下)后")  # 直接跟在名字后面，说的还是这个产品：「K1 质保 2 年」
# 从「品牌 + 名字」里认型号时，这些不是型号
_NOT_CODE = re.compile(r"spf|pa|ipx?|iso|usb|hdmi|wifi|type|app|cad|pdf|mp|cat|ph|pm|bt|h\d{3}|v\d")
_NOT_NAME = re.compile(r"[全所各每任旗只仅主推卖做新旧老两几多第]|目前|现在|除|对|从|由")
_WORD = r"[^\W\da-z_的是有在为和与及含不等]"


@dataclass(frozen=True)
class Names:
    """一个品牌的产品名。titles 是（写法, 统一叫法），长的在前：「s3扫拖机器人」「s3」都叫「s3」。"""
    words: Words
    rivals: tuple[str, ...] = ()                          # 库里别的品牌
    titles: tuple[tuple[str, str], ...] = ()
    shorts: tuple[tuple[str, str], ...] = ()              # （简称, 全名）
    whole: str = ""                                       # 产品清单写明列全了，才有：资料原文，看有没有「全部帐篷」这种话
    said: dict[str, str] = field(default_factory=dict)    # 提到每个产品的资料原文

    def one(self, subject: str) -> str:
        """「s3扫拖机器人」就是「s3」。"""
        return sentences.drop_kind(subject, self.words)

    def full(self, claim: str) -> str:
        """说法里的简称换成全名，去掉不改变意思的「猫用」。拿不准的不动。"""
        text = normalize(claim)
        head = rf"(?P<head>(?:^|[,;。!?:]|(?:{_any(self.words.brand)})(?:\([a-z .&'-]+\))?){_LEAD_IN})"
        ours = "".join(name for _, name in self.titles)
        text = re.sub(rf"{head}(?P<who>[\u4e00-\u9fff])用(?={self._title})", lambda m: m["head"] if m["who"] in ours else m[0], text)
        for short, name in self.shorts:
            tail = rf"{re.escape(name[len(short):])}|{self.words.kind}"
            text = re.sub(rf"{head}{re.escape(short)}(?!{tail})", lambda m: m[0] if _another(m.string[m.end():]) else m["head"] + name, text)
        return text

    def find(self, text: str) -> list[tuple[int, int, str | None]]:
        """文字里提到的产品：（起, 止, 统一叫法）。看着像另一款的，叫法是 None。text 要先过 normalize。"""
        text, out = self._mask(text), []
        for m in re.finditer(self._title, text):
            name = next(n for w, n in self.titles if re.fullmatch(_spell(w), m[0]))
            end = m.end()
            if (kind := re.match(rf"(?:{self.words.kind})", text[end:])) and self.one(name + kind[0]) == name:  # 资料写「s3 扫拖机器人」，说法写「s3 机器人」
                end += kind.end()
            before = text[:m.start()]
            odd = _another(text[end:]) or _ANOTHER_BEFORE.search(before) or before and not _PARTICLE.search(before)
            out.append((m.start(), end, None if odd else name))
        return out

    def mentions(self, claim: str) -> set[str | None]:
        """说法里提到的所有产品，写在中间的简称也算：「松烟搭配鹤汀使用」。"""
        text = self.full(claim)
        found = self.find(text)
        for start, end, _ in reversed(found):
            text = text[:start] + " " + text[end:]
        return {name for *_, name in found} | {name for short, name in self.shorts if short in text}

    def another(self, claim: str) -> bool:
        """说的是产品名前后带着型号、版本的另一款：「鹤汀精华+ 的浓度」「新款 K1」。"""
        text = self._mask(claim)
        return any(_another(text[end:]) or _ANOTHER_BEFORE.search(text[:start]) for start, end, _ in self.find(claim))

    def stranger(self, claim: str) -> bool:
        """说的是资料里没有的东西：名字后面接着没见过的字（「松烟面霜沐浴油」），或者只有开头像（「松烟夜霜」「K3」「旗舰版」）。"""
        text = self.full(claim)
        found, masked = self.find(text), self._mask(text)
        if any(name and not self._fits(masked[end:], name) for _, end, name in found):
            return True
        titles = {w for w, _ in self.titles}
        alike = _any(w[:2] for w in titles if re.match("[\u4e00-\u9fff]{2}", w) and not _PLAIN.fullmatch(w[:2]))
        alike += "".join(rf"|{x}" for x, has in ((r"[a-z]+ ?\d", r"[a-z]+\d"), (rf"{_WORD}{{1,3}}版(?![本面])", ".*版$")) if any(re.match(has, w) for w in titles))
        starts = {start for start, *_ in found}
        return any(m.end() not in starts and re.match(alike, masked[m.end():]) and not _NOT_CODE.match(masked[m.end():])
                   for m in re.finditer(rf"(?:^|[@,;。]){_LEAD_IN}(?!@)", masked))

    def about(self, claim: str) -> str | None:
        """整条说法说的是哪个产品。提到两个、拿来比较、名字前后有没见过的东西，都返回 None。"""
        text = self.full(claim)
        found = self.find(text)
        if len({name for *_, name in found}) != 1 or not (name := found[0][2]) or VERSUS.search(text) or any(r in text for r in self.rivals):
            return None
        masked = self._mask(text)
        if re.search("那款|赠品", masked) or not re.fullmatch(rf"(?:{_USERS})?{_LEAD_IN}@*{_LEAD_IN}", masked[:found[0][0]]) or not all(self._fits(masked[end:], name) for _, end, _ in found):
            return None
        for start, end, _ in reversed(found):
            masked = masked[:start] + masked[end:]
        return None if re.search(self.words.kind, masked) else name  # 剩下的话里还有别的产品：「风绳匠双人帐」

    def about_quote(self, text: str, start: int, end: int) -> set[str | None]:
        """资料 text[start:end] 这一段说的是哪些产品。这一段开头没写的，往前找最近的一个；中间又提了一次品牌的，不往前找。"""
        found, masked = self.find(text), self._mask(text)
        inside = [(a, name) for a, _, name in found if start <= a < end]
        out = {name for _, name in inside}
        before = [(b, name) for a, b, name in found if a < start]
        opens = inside and re.fullmatch(rf"[@\W]*{_LEAD_IN}", masked[start:inside[0][0]])
        if before and not opens and "@" not in masked[before[-1][0]:start + 1]:
            out.add(before[-1][1])
        return out

    def covers(self, general: str, name: str) -> bool:
        """「猫粮」管得到「冻干双拼猫粮」。清单列全了、都是「…帐」、资料又写过「全部帐篷」时，「帐篷」管得到「云脊 2 双人帐」。"""
        titles = {n: [w for w, x in self.titles if x == n] for _, n in self.titles}
        if len(general) < 2 or name not in titles:
            return False
        if any(w.endswith(general) for ws in titles.values() for w in ws):
            return any(w != general and w.endswith(general) for w in titles[name])
        return bool(re.search(f"(?:全部|所有|全系列?|全线){re.escape(general)}", self.whole)) and {max(ws, key=len)[-1] for ws in titles.values()} == {general[0]}

    def instead(self, claim: str, general: str) -> str:
        """说法里的产品名换成管得到它的统称，没有统称就去掉，只剩品牌。"""
        for start, end, _ in reversed(self.find(claim)):
            claim = claim[:start] + general + claim[end:]
        return claim

    def strip(self, text: str) -> str:
        """去掉品牌名和产品名：「云脊 2」里的 2 不是说法的数字。"""
        names = _any((name for _, name in self.titles), _spell)
        return re.sub(names, " ", self._mask(self.full(text)).replace("@", " "))

    @cached_property
    def _title(self) -> str:
        return _any((w for w, _ in self.titles), _spell)

    def _mask(self, text: str) -> str:
        """品牌名换成同样长的 @，位置不变。"""
        return re.sub(rf"(?:{_any(self.words.brand)})(?:\([a-z .&'-]+\))?", lambda m: "@" * len(m[0]), text)

    def _fits(self, after: str, name: str) -> bool:
        """名字后面接得上：标点、动词、数字，或者这个产品的资料里写过的部位（「机身」）。"""
        after = after.lstrip()
        return (not after or any(rx.match(after) for rx in (_NEXT, _HOW, _SERVICE, VERSUS)) or sentences.is_predicate(after)
                or after[:2] in self.said.get(name, ""))


def _another(after: str) -> bool:
    if re.match(r"\s*\d", after):  # 「云脊 2 1.9 千克」是重量，「冻干双拼 2.0」是另一款
        after = after.lstrip()
        return not any(q.start == 0 for q in (*quantities(after, more=True), *years(after)))
    return bool(_ANOTHER.match(after))


def _any(words: Iterable[str], spell: Callable[[str], str] = re.escape) -> str:
    return "|".join(map(spell, sorted({w for w in words if w}, key=len, reverse=True))) or "(?!)"


@lru_cache(maxsize=4096)
def _spell(name: str) -> str:
    """型号里的空格可有可无；前后不能还连着字母数字：「S3」不是「S30」，「云脊 2」不是「云脊 20」。"""
    parts = re.findall(r"[a-z]+|[\d.]+|[^a-z\d. ]+", name)
    body = "".join(re.escape(p) + (" ?" if nxt and p[-1].isascii() and nxt[0].isascii() else "") for p, nxt in zip(parts, [*parts[1:], ""]))
    return (r"(?<![a-z\d])" if name[0].isascii() else "") + body + (r"(?![a-z\d]|\.\d)" if name[-1].isascii() else "")


def _headings(text: str, kind: str) -> set[str]:
    """资料开头写的名字：「品牌 + 名字」。text 里的品牌名已换成 @。动词开头的、带「是、的」的不是名字。"""
    out = {m[1] for m in re.finditer(rf"(?:^|@|[,;。!?])([a-z]{{1,6}}\d{{1,4}}[a-z]{{0,2}}(?: (?:{_TIER})\b)*)(?![a-z\d])", text) if not _NOT_CODE.match(m[1])}
    out |= {m[1] for m in re.finditer(rf"@({_WORD}{{1,6}}\d{{1,3}})(?={_WORD}{{0,2}}(?:{kind})|:|的|售价|定价|价格|现在|现价)", text)}  # 「云脊 2 售价」
    out |= {m[1] for m in re.finditer(rf"@({_WORD}{{2,8}}?(?:{kind}){FORM}?)", text)}
    out |= {m[1] for m in re.finditer(rf"(?:^|@|[,;。!?])({_WORD}{{2,3}}版)(?![本面])", text)}
    return {x for x in out if not _NOT_NAME.match(x) and not sentences.is_predicate(x)}


def learn(facts: list[dict[str, Any]], brand: list[str], nouns: set[str]) -> Names:
    """从资料里学：产品清单，和写在资料开头的名字。"""
    ours, others = [], []
    for f in facts:
        entity = normalize(str(f.get("entity") or ""))
        (ours if any(w and w in (entity or normalize(str(f.get("fact") or ""))) for w in brand) else others).append(f)
    words = sentences.learn(ours, brand, nouns)
    draft = Names(words)
    texts = [draft._mask(normalize(str(f.get("fact") or ""))) for f in ours]
    found = {*words.names}.union(*(_headings(t, words.kind) for t in texts))
    series = _any(m[1] for n in found if (m := re.fullmatch(r"([a-z]+|[\u4e00-\u9fff]+)\d+", n)))  # 知道有「云脊 2」，句子中间的「云脊 4」也是型号
    found |= {m[0] for t in texts for m in re.finditer(rf"(?<![a-z\d])(?:{series})\d+(?![a-z\d])", t)}
    names = {draft.one(n) for n in found}
    titles = {(w, draft.one(w)) for w in found} | {(n, n) for n in names}
    titles |= {(n + kind, n) for n in names for code, kind in words.called if n.endswith(code) and draft.one(n + kind) == n}
    out = Names(words, tuple({normalize(str(f.get("entity") or "")) for f in others} - {""}), tuple(sorted(titles, key=lambda x: (-len(x[0]), x))),
                _shorts({w for w, _ in titles}, "。".join([*texts, *found, *(normalize(f"{f.get('fact') or ''}。{f.get('products') or ''}") for f in others)]), nouns),
                "。".join(texts) if any(f.get("product_list_complete") is True for f in ours) else "")
    for text in texts:
        for name in {name for *_, name in out.find(text)} - {None}:
            out.said[name] = out.said.get(name, "") + text
    return out


def _shorts(titles: set[str], library: str, nouns: set[str]) -> tuple[tuple[str, str], ...]:
    """去掉末尾品类词的简称。品类词要有依据（词表里有、资料里单独用过、几个产品都这么结尾），简称在全库里不能有别的意思，也不能同时对上「清月精华」「清月精华水」。"""
    def is_kind(tail: str) -> bool:
        return tail in nouns or bool(re.search(rf"(?:^|[@,;。的]){tail}", library)) or sum(t.endswith(tail[-2:]) for t in titles) > 1
    out = [(t[:-k], t) for t in titles for k in (2, 3) if len(t) - k >= 2 and re.fullmatch("[\u4e00-\u9fff]+", t) and is_kind(t[-k:])]
    return tuple(sorted((s, t) for s, t in out if library.count(s) == library.count(t) and not _PLAIN.fullmatch(s) and s not in nouns
                        and not any(re.search(f"{t}[\u4e00-\u9fff]", w) for w in titles)))
