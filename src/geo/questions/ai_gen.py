"""AI 生成基准问句 + 批量加入 + 确认 + 改层（docs/18）。

两版制：formal=正式题库（冻结）/candidate=候选题（draft）。
LLM 生成与批量加入只进 candidate；确认=并入 formal（frozen=true）。
AI 出的题由程序逐题检查（rules.py），不合格的不进题库；不够数最多再要一次，仍不够就照实返回少了几题。
"""
from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..facts.store import usable_facts
from ..llm.client import LLMError
from ..llm import usage
from ..llm.client import complete_json_at_once as complete_json

FORMAL_VERSION = "formal"
CANDIDATE_VERSION = "candidate"

from ..utils.product_match import brand_config, find_mentions, match_product, own, product_name  # noqa: F401  （共用 matcher）
from ..utils.soft_delete import audit, live
from .rules import LAYERS, LONGEST, SHORTEST, Scope, alike, category_names, guess_layer, is_brand, make_scope, problem, review_note, split_count, tidy

MAX_FACTS = 8       # 告诉模型几条事实
MAX_EXISTING = 40   # 告诉模型几道已有的题
WAITS = (300.0, 230.0)  # 第一次、第二次各最多等几秒，大半是在排队。合计要小于 frontend/nginx.conf 的 600 秒
_SCENE = re.compile("适合|适用|用于|家庭|人群|场景|企业|用户|肤质")
_FACT_ORDER = {"feature": 0, "spec": 1, "price": 2}


class NoCategory(ValueError):
    """品类没有填，出的题会看不出问的是什么。接口层转 422。"""


# 每层几句真人会说的话，买东西的和公司用软件的轮着来。只示范口气，不带品牌。同一层的几句问的是不同的事，模型会照着换角度
EXAMPLES = {
    "A": ("头一回自己买洗衣机，该从哪看起", "没用过考勤软件，一般要花多少钱", "洗衣机哪些功能买回来根本用不上", "考勤软件都分哪几种，差别大不大"),
    "B": ("家里刚添了宝宝，买什么样的洗衣机放心", "店里就八个人轮班，用什么考勤软件合适", "卫生间只有两平米，放得下多大的洗衣机", "工地上老是没信号，考勤软件还能打卡吗"),
    "C": ("两千块左右想换个洗衣机有推荐的吗", "不按人头收费的考勤软件帮我推荐几个", "洗衣机哪个牌子用着省心"),
    "D": ("滚筒和波轮的洗衣机到底哪个洗得干净", "考勤软件是用手机打卡的好还是刷脸的好", "洗衣机买带烘干的还是单买一台烘干机"),
    "E": ("洗衣机用上三五年是不是就老出毛病", "考勤软件出了故障一般多久有人来管"),
    "F": ("听说滚筒洗衣机特别费水，是真的吗", "考勤软件的防代打卡功能到底有没有用", "洗衣机开热水洗会不会把衣服洗坏"),
    "G": ("某某洗衣机用过的人觉得怎么样", "某某考勤软件收费贵不贵，能先试用吗", "某某洗衣机脱水的时候抖得厉害吗"),
}

SYS = f"""你帮忙收集普通人会问 AI 的话。这些话会原样发给豆包、DeepSeek，看它们怎么回答。

每一题先写 who：一个具体的人，碰上了什么事，才拿起手机来问。再写 text：照他平时说话的样子，把这件事问出来，读着要顺。
例如 who 是「刚租了房，卫生间很小」，text 是「卫生间只有两平米，放得下多大的洗衣机」；who 是「开奶茶店，店员老忘打卡」，text 是「店员老忘打卡，考勤软件会自动提醒吗」。
每题的 who 都换一个人、换一件事，不要都是「第一次买」。

不像真人的写法，写了就作废：
- 问卷：「有哪些常见类型」「有哪些核心功能」「折叠方式有几种」「按结构分有哪几类」「适合哪些人用」
- 报告：「噪音表现如何」「主要优势是什么」「该关注哪些参数」「主要看哪些功能」「有哪些值得入手的款」
- 不通顺：「功能多价格低洗衣机有推荐吗」少了「的」，「洗衣机都有啥区别吗」前后不搭，「排行榜前几名是谁」问的不是人，「想用手机打考勤软件」动词配错了
- 不合情理：拿它去做它管不了的事，或者问的事明摆着，不用问
- 硬拼：「售后麻烦不麻烦，洗衣机服务如何」「除菌有用吗，洗衣机真能除」，一件事拆成两半各问一遍
- 只有一个名词加一个问法，什么情况都没说：「洗衣机排行榜有哪些」

硬性规定，有一条不符合这题就作废：
1. 一句话只问一件事，{SHORTEST} 到 {LONGEST} 个字，十几个字最常见。字数由程序来查，不要一个字一个字地数，也不要为了凑字数加字。句末不加标点。每题都要是一句完整的问话，「给爸妈买操作简单的洗衣机」「滚筒和波轮洗衣机区别」只有半句，不算。中间可以有逗号，但不要每题都写成「什么情况，买哪种」这一个样子，至少一半的题一口气说完。
2. 每题都要原样出现「品类的叫法」里的一个词，让人单独看这一题就知道问的是什么。不写「这类产品」「同类产品」「该产品」「这款」。
3. 只有 G 层写品牌名，而且 G 层每题都要写。其他层不写品牌名，也不写我们的产品型号。哪一层都不写别的品牌。
4. 不替回答下结论，不写「难道」「公认」「必买」「为什么这么好」。
5. 不写「现在」「最近」「今年」「最新」「新款」这类时间词，也不写年份。
6. 每题问的事都不一样，不能只换一两个字。「分哪几种」「看什么功能、参数、成分」「从哪看起」「排行榜」「有没有用」「求推荐」这些说法，每种最多用一次；同一种开头、收尾或口头词（啥、咋、靠谱、稳）最多用两次。不要和「已经有的题」重复。

同一层要几题，就从几件不同的事去问，例如：买多大的够用，花多少钱算正常，哪个功能买了用不上，头一回买容易在哪吃亏，放不放得下，难不难学，坏了找谁，换一家麻不麻烦。用得上才写，用不上就另想。

「品牌资料」用来知道卖什么、客户在意什么：资料里写了静音，就有人会问晚上洗会不会吵到楼下。不要照抄里面的参数，也不要写成一看就是冲着我们产品问的。

写完看一遍就交，不用反复改。只输出 JSON：{{"questions": [{{"who": "谁，碰上了什么事", "text": "题目", "intent_layer": "层的字母"}}]}}"""


def _pick_facts(facts: list[dict[str, Any]], scope: Scope) -> list[str]:
    """挑几条能看出卖什么、给谁用的事实。每个产品先占一条，写到人群和场景的优先。"""
    facts = sorted(facts, key=lambda f: (not _SCENE.search(f["fact"]), _FACT_ORDER.get(f.get("fact_type"), 3)))
    seen: set[str | None] = {None}
    first, rest = [], []
    for f in facts:
        new = scope.names.mentions(f["fact"]) - seen
        (first if new else rest).append(f["fact"][:100])
        seen |= new
    return (first + rest)[:MAX_FACTS]


def _lines(title: str, rows: list[str]) -> str:
    return f"{title}：\n" + "\n".join(f"- {r}" for r in rows) + "\n" if rows else ""


def _ask(about: str, want: dict[str, int], existing: list[str], rejected: list[dict[str, str]], wait: float, strategy: str = "natural") -> list[dict[str, Any]]:
    """要一次题。答得不是题目就抛 LLMError。"""
    want = {k: n for k, n in want.items() if n}
    instructions = SYS
    if strategy != "natural":
        rule = ("写出用户身份、预算或使用情境，10 到 80 个字。" if strategy == "scenario"
                else "明确指定推荐数量、对比维度或回答格式，10 到 120 个字。")
        instructions = SYS[:SYS.index("1. 一句话")] + "1. " + rule + "\n" + SYS[SYS.index("2. 每题"):]
    if strategy == "structured":  # 这一类就是要写清数量、维度和格式，不能又叫它别像问卷、别像报告
        instructions = re.sub(r"(?m)^- (?:问卷|报告)：.*\n", "", instructions)
    out = complete_json(instructions, about + _lines("已经有的题，不要重复", existing[-MAX_EXISTING:])
                        + _lines("上次这些题没有用上，不要再犯", [f"{r['text']}（{r['reason']}）" for r in rejected])
                        + _lines("每一层是什么意思，和真人会怎么说（只学口气，不要照着句子换词）",
                                 [f"{k} {name}：{what}。{how}。例如：「{'」「'.join(EXAMPLES[k])}」" for k, (name, what, how) in LAYERS.items() if k in want])
                        + f"这次要 {sum(want.values())} 题：" + "，".join(f"{k} {n} 题" for k, n in want.items()), timeout=wait)
    qs = out.get("questions") if isinstance(out, dict) else None
    qs = [q for q in qs if isinstance(q, dict) and tidy(q.get("text"))] if isinstance(qs, list) else []
    if not qs:
        raise LLMError("模型没有按要求给出题目，请再点一次")
    return qs


def generate(brand: str | None = None, competitor: str | None = None, count: int = 10,
             intent_layers: list[str] | None = None, language: str = "zh",
             audience: str | None = None, scene: str | None = None, *, product_id: str,
             strategy: str = "natural", is_fixed: bool = False) -> dict[str, Any]:
    variants, exclude = brand_config(product_id)
    category = (col("products").find_one(live({"product_id": product_id})) or {}).get("category")
    if not category_names(category):
        raise NoCategory(f"「{product_name(product_id)}」还没有填品类，出的题会看不出问的是什么。"
                         "请管理员点顶部品牌名旁边的 ✎，把品类写具体，例如「扫地机器人」，再来出题")
    brand_word = brand if brand in variants else product_name(product_id)
    others = [v for v in variants if v != brand_word]
    layers = [k for k in LAYERS if k in (intent_layers or LAYERS)] or list(LAYERS)
    facts = usable_facts(product_id)
    scope = make_scope(category, facts, variants, exclude, competitor)
    about = (f"品牌：{brand_word}" + (f"（也写作 {'、'.join(others)}）" if others else "") + "\n"
             f"品类的叫法：{'、'.join(scope.words)}\n"
             + (f"目标客户：{audience}\n" if audience else "") + (f"使用场景：{scene}\n" if scene else "")
             + (f"竞品，哪一题都不能写：{'、'.join(scope.rivals)}\n" if scope.rivals else "")
             + _lines("品牌资料", _pick_facts(facts, scope)) + f"语言：{language}\n")
    quota = split_count(count, layers)
    most = max(quota.get("G", 0), count // 5)  # 带品牌名的最多几题

    existing = [q["text"] for q in col("questions").find(live({"product_id": product_id})).sort("_id", 1)]
    good: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    warnings: list[str] = []
    not_given = 0

    def check(text: str, layer: Any) -> tuple[str | None, str | None]:
        """（层, 不合格的原因）。"""
        if why := problem(text, scope, existing, strategy):
            return None, why
        ours = is_brand(text, scope)
        layer = guess_layer(text, scope.words, ours) or (layer if layer in LAYERS and layer != "G" else None)
        if not layer:
            return None, "分不清是哪一层的题"
        if layer not in layers:
            return None, f"这次没有要「{LAYERS[layer][0]}」这一层的题"
        if ours and sum(q["contains_brand_word"] for q in good) >= most:
            return None, "带品牌名的题够了，最多占两成"
        return layer, None

    for attempt, wait in enumerate(WAITS, 1):
        got = Counter(q["intent_layer"] for q in good)
        left = count - len(good)
        want: dict[str, int] = {}
        for k in sorted(layers, key=lambda k: got[k] - quota[k]):  # 缺得多的先补
            want[k] = min(left - sum(want.values()), max(0, quota[k] - got[k]))
        try:
            with usage.about("questions", product_id):
                qs = _ask(about, {k: want[k] for k in layers}, existing, rejected, wait, strategy)
        except Exception as e:  # noqa: BLE001  # 连不上、超时、格式不对
            if attempt == 1:
                raise
            warnings.append(f"第二次没有要到题：{str(e)[:150]}")
            break
        not_given += max(0, left - len(qs))
        for q in qs:
            if len(good) == count:
                break
            text = tidy(q["text"])
            layer, why = check(text, q.get("intent_layer"))
            if why:
                rejected.append({"text": text, "reason": why})
                continue
            existing.append(text)
            good.append({"text": text, "intent_layer": layer, "contains_brand_word": layer == "G"})
        if len(good) == count:
            break

    now = datetime.now(timezone.utc)
    if good:
        col("questions").insert_many([{
            "question_id": f"q-{uuid.uuid4().hex[:8]}", "question_set_version": CANDIDATE_VERSION, **q, "is_time_sensitive": False,
            "status": "draft", "source": "ai", "strategy": strategy, "is_fixed": is_fixed, "frozen": False, "product_id": product_id, "created_at": now} for q in good])
    brand_n = sum(q["contains_brand_word"] for q in good)
    if good and brand_n / len(good) > 0.2:
        warnings.append(f"带品牌名的题占 {brand_n / len(good):.0%}，超过两成")
    if lost := [LAYERS[k][0] for k in layers if quota[k] and k not in {q["intent_layer"] for q in good}]:
        warnings.append(f"这几层一题都没有：{'、'.join(lost)}")
    return {"version": CANDIDATE_VERSION, "asked": count, "added": len(good), "missing": count - len(good),
            "skipped": len(rejected), "rejected": rejected, "not_given": not_given,
            "brand_ratio": round(brand_n / len(good), 3) if good else 0, "warnings": warnings}


def batch_add(version: str = CANDIDATE_VERSION, items: list[str] | None = None,
              *, product_id: str, layers: dict[str, str] | None = None, source: str = "manual", group: str = "",
              strategy: str = "natural", is_fixed: bool = False) -> dict[str, Any]:
    """人自己加的题：只去重、分层，不拦；有诱导、不合规矩的写上 review_note，要人点名选了才定稿。规则分不出的层留空，页面上由人来选。layers 是已经知道的层，行业模板里写好了。"""
    items = items or []
    variants, exclude = brand_config(product_id)
    category = (col("products").find_one(live({"product_id": product_id})) or {}).get("category")
    words, scope = category_names(category), make_scope(category, usable_facts(product_id), variants, exclude)
    existing = [q["text"] for q in col("questions").find(live({"product_id": product_id}))]
    added = skipped = unsorted = flagged = 0
    for text in items:
        text = (text or "").strip()
        if not text or any(alike(text, e) for e in existing):
            skipped += 1
            continue
        existing.append(text)
        ours = bool(find_mentions(text, variants, exclude))
        note = review_note(text, scope, strategy)
        flagged += note is not None
        layer = "G" if ours else (layers or {}).get(text) or guess_layer(text, words, ours)
        col("questions").insert_one({
            "question_id": f"q-{uuid.uuid4().hex[:8]}", "question_set_version": version,
            "text": text, "intent_layer": layer, "contains_brand_word": ours,
            "is_time_sensitive": False, "status": "draft", "source": source,
            "frozen": False, "product_id": product_id, "group": group, "strategy": strategy, "is_fixed": is_fixed,
            "review_note": note, "created_at": datetime.now(timezone.utc),
        })
        added += 1
        unsorted += layer is None
    return {"version": version, "added": added, "skipped": skipped, "unsorted": unsorted, "flagged": flagged}


def set_layer(question_id: str, layer: str, actor: dict[str, Any], *, product_id: str) -> dict[str, Any]:
    """人工改一题的层，标准库里的也能改（docs/03 §4）。题目不存在抛 KeyError，层不对抛 ValueError。"""
    which = live({"question_id": question_id, "product_id": own(product_id)})
    q = col("questions").find_one(which)
    if not q:
        raise KeyError(question_id)
    if layer not in LAYERS:
        raise ValueError(f"层只能是 {'、'.join(LAYERS)}")
    if (layer == "G") != bool(q.get("contains_brand_word")):
        raise ValueError("带品牌名的题只能是「品牌守卫」" if layer != "G" else "这题没有品牌名，不能归到「品牌守卫」")
    old = col("questions").find_one_and_update({**which, "_id": q["_id"]}, {"$set": {"intent_layer": layer}})
    if old and old.get("intent_layer") != layer:
        audit("question_layer_changed", actor=actor, target=question_id,
              detail={"product_id": product_id, "from": old.get("intent_layer"), "to": layer})
    return {"question_id": question_id, "intent_layer": layer}


def set_group(ids: list[str], group: str, actor: dict[str, Any], *, product_id: str) -> int:
    """给一批题归组，空的是不归组。只是方便找，不影响采集和统计。"""
    n = col("questions").update_many(live({"question_id": {"$in": ids}, "product_id": own(product_id)}), {"$set": {"group": group}}).matched_count
    audit("questions_grouped", actor=actor, target=product_id, detail={"group": group, "questions": n})
    return n


def confirm(ids: list[str] | None = None, version: str = CANDIDATE_VERSION,
            product_id: str | None = None) -> int:
    """确认=候选题并入正式池 formal（frozen=true）。product_id 限定只确认本产品的草稿。"""
    q: dict[str, Any] = {"status": "draft", "question_set_version": version}
    if ids:
        q["question_id"] = {"$in": ids}
    else:  # 整批定稿时，等人看的题不跟着进
        q["review_note"] = None
    if product_id:
        q["product_id"] = product_id
    return col("questions").update_many(
        live(q), {"$set": {"question_set_version": FORMAL_VERSION, "status": "frozen", "frozen": True}}
    ).modified_count
