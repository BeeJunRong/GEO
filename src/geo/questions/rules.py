"""题目的规则：分到哪一层，能不能进题库（docs/03）。不用模型。

规则只认得出常见的说法。分层拿不准就返回 None，由人来选，不猜。
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any

from ..scoring.claims import _MAIN_KINDS
from ..scoring.names import Names, learn
from ..scoring.quantities import normalize
from ..utils.product_match import find_mentions

# 层 -> （名称, 定义, 怎么认）。和 docs/03 §1 的表一致，出题时原样告诉模型
LAYERS = {
    "A": ("品类发现", "发现某品类下有哪些选择", "刚开始了解，问有哪些种类、怎么挑；没说谁用，也没说预算"),
    "B": ("场景需求", "特定使用场景下的需求", "说了谁用、家里什么情况，或者在什么场合用"),
    "C": ("推荐排行", "求推荐/排行/值得入手", "要具体的名单或排行，或者问某个价位买哪款；没说谁用"),
    "D": ("对比", "两类事物对比取舍", "同一个品类里的两种类型二选一，不比品牌"),
    "E": ("口碑", "质量/口碑/售后评价", "问用得久不久、售后好不好、用过的人怎么说"),
    "F": ("事实核验", "验证某说法真伪/常识", "问一个说法对不对、一个词什么意思、某个功能有没有用"),
    "G": ("品牌守卫", "直接针对品牌本身的提问", "写了品牌名的都算，不管问的是什么"),
}
SHARES = {"A": 20, "B": 20, "C": 20, "D": 10, "E": 10, "F": 10, "G": 10}  # docs/03 §3，百分比
SHORTEST, LONGEST = 10, 25
DUP_THRESHOLD = 0.8  # 相似度阈值：与已有问句 ratio>=0.8 视为重复

# 这几层的说法比较专，碰上两种就是拿不准
_CUES = {layer: re.compile(rx) for layer, rx in {
    "B": r"家里|家中|家有|[我咱]家|电梯|小区|宿舍|住校|[一二两三四五六七八九十\d高]楼|养.{0,3}[猫狗]|[猫狗]毛|宠物|老人|老年|长辈|(?<!新手)(?:爸妈|父母)|婆婆|奶奶|妈妈|爸爸|孩子|小孩|宝宝|婴儿|孕|学生|上班|打工|"
         r"租房|出租屋|独居|[大小]户型|复式|别墅|地毯|地板|瓷砖|门槛|出差|办公|户外|旅行|旅游|通勤|熬夜|徒步|露营|健身|敏感肌|[敏干油]皮|痘|换季|[春夏秋冬]天|秋冬|"
         r"小公司|初创|创业|起步|(?<!的)人(?:不多|很?少)|中小企业|团队|门店|连锁|工厂|销售|财务|会计|员工|老板|(?:\d|[一二两三四五六七八九十百几])[来多]?个?人|适合|经常|平时|送(?:人|礼|给|男|女|爸|妈|老)",
    "D": r"还是(?!智商税|噱头|鸡肋|[得要很挺有没会能])|[和跟与].{1,14}(?:区别|差[别距异]|差在?哪|差多少|不一样|有[什啥]么?不同)|对比|相比|vs|(?:[和跟与])(?:(?!(?<!应)用|适合)[^,，。]){1,12}(?:哪[个种款类]|怎么选|更)|(?<!价)比(?![较如价例])[^,，。]{1,12}[好强]",
    "E": r"质量|口碑|售后|耐用|耐造|用[得久]久|用久了|用.{0,3}[几一二两三四五\d]年|散架|寿命|评价|返修|维修|保修|故障|毛病|翻车|[好差]评|投诉|(?<!不)后悔|容易坏|坏了|真实感受|用过的",
    "F": r"越.{1,12}越|是真的吗|真的(?:有用|能|会|假)|是不是|智商税|噱头|鸡肋|什么意思|啥意思|代表什么|^(?!.*(?:最|关键|重[要点]|注意|看重|标准|前提|[优缺]点|[好坏]处)).*(?<![别同异距的])是(?:什么|啥)|什么是|有没有(?:用|必要)|有必要|原理",
}.items()}
_WHOM = ("猫狗宠", "婴宝孩童娃孕", "老")  # 品类已经写明给谁用的，再说一遍不算场景：「新手养猫怎么挑猫粮」
_YES_NO = re.compile(r"吗$|会不会|能不能|要不要|需不需要|可不可以")  # 问是不是这样：核验、口碑、场景都常这么问
_BUY = re.compile(r"推荐|排行|排名|榜|名单|列[几个]|前[\d一二三五十几]+名|值得|性价比|预算|便宜|平价|哪[个款家].{0,12}(?:好|强|划算|靠谱|合适)|(?:什么|哪些|哪个)(?:牌子|品牌)|(?:用|买|选)(?:什么|啥|哪[个款家])|"
                  r"\d{2,} ?[元块]|[一二两三四五六七八九十几][百千万].{0,2}(?:元|块|左右|以[内下]|出头|档|价位|能|买)")
_LIST = re.compile(r"推荐|排行|排名|榜|名单|列[几个]|前[\d一二三五十几]+名")
_LEARN = re.compile(r"有哪些|有什么|哪[几些]种|哪几类|哪种|分几种|怎么[选挑买]|如何[选挑]|看什么|看哪些|注意什么|注意哪些|什么样的|看重(?:什么|啥|哪)|(?:最[该要应需重关看]|关键|重点|注意).{0,8}是(?:什么|啥)")
# 「买」「选」前面说了一件事（「小区没电梯买……」），多半是在讲自己的情况，不能当成随便问问
_ASIDE = re.compile(r"^[^@,，]*?(?=买|选|挑|换|入手|[,，]|(?<![不能好管实够适费常耐通商家])用)")
_PLAIN = re.compile(r"第[一二]次|头[一二]?[回次]|首次|刚开始|刚接触|新手|小白|外行|完全|不[懂会想知]道?行?|的人|一般|大概|到底|主要|普通|市面上|自己|请问|怎么|如何|应该?|该|值得|想要?|打算|准备|预算|价位|便宜|平价|性价比高?|不高|有限|"
                    r"[\d一二两三四五六七八九十百千万几]+[多来]?[块元]?钱?(?:左右|以[内下]|之?内|出头|上下|档)?|[我要又再去来的]")

_MARK, _OR = "、,，;；/|｜", "以及|还有|或者?|[和与跟及]"
_NOUN = "产品|商品|品类|单品|东西|品牌|牌子|设备|服务|系统|软件|工具|公司|机器"
_THAT = r"(?:[这那此某]|(?<!应)该|(?<![\u4e00-\u9fff])本|(?<![不相合协共])同)"
_VAGUE = re.compile(rf"{_THAT}[类种款个些]?(?:{_NOUN})|{_THAT}类(?!型)")
_THIS_ONE = re.compile(r"(?:[这那此]|(?<!应)该)(?:款(?!式)|家(?!里))")  # 前面写了品牌的除外：「呼噜蓝 S3 这款」
_LEADING = re.compile(r"难道|不就是|岂不|凭什么|公认|众所周知|遥遥领先|吊打|碾压|完爆|闭眼[买入]|必[买入备]|国货之光|是不是最|"
                      r"为什么.{0,14}(?:最[好强]|[这那]么[好火强香]|更[好强]|受欢迎|值得|都[选买说推])")
_ASKS = re.compile(r"什么|啥|哪|怎么|怎样|咋|真的假的|如何|多少|多[大久长重高]|几|[吗么呢]$|吗[,，]|谁|推荐|排行|列|还是|有没有|[是能可]否|(.{1,3})[不没]\1|[不没]$")
# 问卷、报告的写法，和只有一串词的搜索词
_STIFF = re.compile(r"(?:看|关注|注意|了解|考虑|具备|懂)(?:哪|什么|啥)[些几]?[个种]?(?:参数|指标|功能|常识|类型)|(?:哪[些几]|常见)[种类]?类型|核心功能|主打什么|主要优势|如何$|方式有几种|[按从].{1,4}分[^,，]{0,12}[几哪]|"
                    r"^(?!.*(?:求|有没有|有哪|有什么|有啥|帮|给我|想|来)).*(?:推荐|区别|排名|排行榜?|前几名|名单)$")
_DATED = re.compile(r"现在|目前|当前|如今|眼下|最近|近期|最新|新款|新出|刚(?:出的|出来|上市|上架|发布)|[今明去前]年|[本这]个?月|[今昨明]天|这阵子|这段时间|[这近][两几]年|20\d\d年|20[23]\d款|"
                    r"双(?:十[一二]|1[12])|(?<!\d)618(?!\d)|大促|年货节|黑五")
_PREFIX = re.compile(r"(?:企业级?|公司|商用|家用|家庭|个人|智能|全?自动|便携式?|专业)+")
_LOOSE = {"软件", "系统", "平台", "工具", "设备", "机器", "服务", "产品", "用品", "电器", "应用"}  # 只剩这些，什么都能算


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def tidy(text: Any) -> str:
    """去掉句末的标点：自带的题集就没有，数字数时也不算它。"""
    return re.sub(r"[\s?？!！。.,，]+$", "", str(text or "")).strip()


def _split(text: str) -> list[str]:
    """拆开并列的几个词。「和」两边都有两个字才拆：「永和豆浆」「和平鸽」不拆。"""
    text = re.sub(rf"(?<=\S)\s+(?:{_OR})(?=\S\S)|(?<=\S\S)(?:{_OR})\s+(?=\S)", " ", text)  # 「云帚 和净小七」
    words = re.split(rf"[\s{_MARK}]+|(?<=[^\s{_MARK}]{{2}})(?:{_OR})(?=[^\s{_MARK}]{{2}})", text)
    return [w for w in words if w and not re.fullmatch(_OR, w)]


def _in_brackets(outer: str, inner: str) -> list[str]:
    """括号里写的是另一种叫法才要：「（CRM）」「（扫地机）」要，「（家用）」「（婴幼儿）」不要。"""
    pairs = {outer[i:i + 2] for i in range(len(outer) - 1)}
    return [w for w in _split(inner) if re.fullmatch(r"[a-z]{2,}", w) or w in _MAIN_KINDS
            or w not in _LOOSE and not re.search(r"[用型版类款]$", w) and (w[-1] == outer[-1:] or w.endswith(tuple(_LOOSE)) or any(p in w for p in pairs))]


def category_names(category: str | None) -> list[str]:
    """品类的几种叫法。没填、只填了「其他」时是空的。「企业报销软件」也认「报销软件」。"""
    # 「CRM 软件」是一个词，「扫地机器人 扫地机」「CRM 客户管理系统」是两个
    text = re.sub(r"(?<=[a-z\d])\s+(?=[a-z\d]|[\u4e00-\u9fff]{1,3}(?![\u4e00-\u9fff]))", "", (category or "").lower())
    said: list[str] = []
    for outer, inner in re.findall(r"([^(（【]*)(?:[(（【]([^)）】]*)[)）】]?)?", text):
        said += _split(outer)
        said += _in_brackets(said[-1], inner) if said else []
    said = [w for w in said if w not in ("其他", "其它")]
    core = [_PREFIX.sub("", w, count=1) if _PREFIX.match(w) else w for w in said]
    return list(dict.fromkeys([*said, *(w for w in core if len(w) > 1 and w not in _LOOSE)]))


def _hide(text: str, words: list[str]) -> str:
    """把品类的叫法换成 @。「合同软件」里的「同软件」不是指代，「户外电源」不等于问的是户外场景。"""
    return re.sub("|".join(map(re.escape, sorted(words, key=len, reverse=True))) or "(?!)", "@", text)


def guess_layer(text: str, words: list[str], brand: bool = False) -> str | None:
    """按说法分层，拿不准返回 None。words 是品类的叫法。"""
    if brand:
        return "G"
    text = _hide(_squash(tidy(text)), words)
    whom = "".join(g for g in _WHOM if set(g) & set("".join(words)))
    if found := [layer for layer, rx in _CUES.items() if any(layer != "B" or not set(m[0]) & set(whom) for m in rx.finditer(text))]:
        unsure = len(found) > 1 or found == ["B"] and _YES_NO.search(text) or found == ["E"] and _LIST.search(text)
        return None if unsure else found[0]
    if (m := _ASIDE.search(text)) and len(_PLAIN.sub("", m[0])) > 2:
        return None
    if re.search("会不会|是不是", text):  # 「便宜的……会不会散架」问的不是买哪款
        return None
    return "C" if _BUY.search(text) else "A" if _LEARN.search(text) and not _YES_NO.search(text) else None


@dataclass(frozen=True)
class Scope:
    """这个品牌的题目认哪些词。"""
    words: list[str]    # 出现一个，就看得出是什么品类
    names: Names        # 资料里的产品名
    brand: list[str]
    exclude: list[str]
    rivals: list[str]


def make_scope(category: str | None, facts: list[dict[str, Any]], brand: list[str], exclude: list[str], rivals: str | None = None) -> Scope:
    names, words = learn(facts, [normalize(w) for w in brand], _MAIN_KINDS), category_names(category)
    # 名字里已经有品类叫法的不看：「报销软件支持手机拍发票」会读出一个「报销软件支持手机」
    kinds = {m[0] for title, _ in names.titles if not any(w in title for w in words) and (m := re.search(rf"(?:{names.words.kind})$", title))}
    # 只认词表里有的类别；比品类还宽的不要：有「扫地机器人」就不认「机器人」
    words += sorted(k for k in kinds & _MAIN_KINDS if not any(k in w for w in words))
    return Scope(words, names, brand, exclude, _rivals(rivals or "", words, {"无", "没有", *words, *_LOOSE, *map(_squash, brand), *(_squash(w) for w, _ in names.titles)}))


def _rivals(text: str, words: list[str], not_rivals: set[str]) -> list[str]:
    """页面上填的竞品名。「云帚 净小七」「云帚和净小七」都是两个；「云帚扫地机器人」只认「云帚」，不然换个说法就拦不住，单认品类又会每题都拦。"""
    out: list[str] = []
    if words:
        text = re.sub(rf"(?<=[^\s{_MARK}]{{2}})(?:{'|'.join(map(re.escape, sorted(words, key=len, reverse=True)))})", " ", text, flags=re.I)
    for part in filter(None, (p.strip() for p in re.split(rf"[{_MARK}\n]", text))):
        found = [w for w in _split(part) if _squash(w) not in not_rivals and len(w) > 1 and not re.fullmatch(r"\d\d?", w)]
        out += found or [part] * (_squash(part) not in not_rivals)
    return list(dict.fromkeys(out))


def is_brand(text: str, scope: Scope) -> bool:
    return bool(find_mentions(text, scope.brand, scope.exclude))


def problem(text: str, scope: Scope, existing: list[str], strategy: str = "natural") -> str | None:
    """这道题为什么不能进题库，没有问题返回 None。existing 是已有的题。"""
    flat, brand = _squash(text), is_brand(text, scope)
    ours = {n for n in scope.names.mentions(text) if n}
    masked = _hide(flat, scope.words)
    if m := _VAGUE.search(masked) or not brand and _THIS_ONE.search(masked):
        return f"「{m[0]}」看不出指的是什么"
    if rival := find_mentions(text, scope.rivals):
        return f"有竞品名「{rival[0]['text']}」"
    if not brand and (code := next((n for n in ours if re.search(r"[a-z\d]", n) and n not in scope.words), None)):
        return f"有自家型号「{code}」，却没写品牌名"
    if not any(w in flat for w in scope.words) and not (brand and ours):
        return f"看不出问的是什么品类，要写出{'或'.join(f'「{w}」' for w in scope.words[:3])}"
    limit = {"natural": LONGEST, "scenario": 80, "structured": 120}[strategy]
    if not SHORTEST <= len(text) <= limit:
        return f"有 {len(text)} 个字，要 {SHORTEST} 到 {limit} 个"
    if not _ASKS.search(flat):
        return "不是一句完整的问话"
    if strategy == "natural" and _STIFF.search(flat):
        return "像问卷或者搜索词，不像真人在问"
    if m := _LEADING.search(flat):
        return f"「{m[0]}」有诱导"
    if m := _DATED.search(flat):
        return f"「{m[0]}」有时效，答案会跟着日子变"
    if old := next((e for e in existing if alike(text, e)), None):
        return f"和已有的「{old}」太像"
    return None


def review_note(text: str, scope: Scope, strategy: str = "natural") -> str | None:
    """人自己写的题要不要再看一眼，返回原因。品类没填时查不了别的，只查诱导。"""
    if scope.words:
        return problem(tidy(text), scope, [], strategy)
    m = _LEADING.search(_squash(text))
    return f"「{m[0]}」有诱导" if m else None


def alike(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, a, b).ratio() >= DUP_THRESHOLD


def split_count(count: int, layers: list[str]) -> dict[str, int]:
    """按 docs/03 §3 的配比分到每层，加起来正好是 count。"""
    share = {k: count * SHARES[k] / sum(SHARES[x] for x in layers) for k in layers}
    out = {k: int(v) for k, v in share.items()}
    for k in sorted(layers, key=lambda k: out[k] - share[k])[:count - sum(out.values())]:
        out[k] += 1
    return out
