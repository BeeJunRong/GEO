"""AI 标注，AI 摘事实、审事实：两个本地模型各自做一遍，互相看不到对方的结论。

- 提示词和打分用的完全分开写；标注模型也不能和打分模型是同一个，否则等于自己给自己判卷。
- 两份分开存，考试只用两边一致的部分（agreement.agreed），不一致的留给人看。
- 结果只能叫「AI 标注」。人核对之前，测出来的是「和 AI 标注的一致率」，不是准确率。
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Callable

GUIDELINE = "g0.1"  # 标注规则的版本，人和 AI 共用。规则一改就升，已标的题会回到待标
CATEGORIES = ("recommend", "mentioned_only", "negative")
VERDICTS = ("supported", "contradicted", "unverified")
ERROR_TYPES = ("factual", "outdated", "confusion", "overclaim", "bad_comparison", "fabricated")
CHUNK = 12  # 一次最多判多少条说法，太多容易漏

Chat = Callable[[str, str, dict[str, Any]], dict[str, Any]]  # (system, user, JSON Schema) -> 对象


def _obj(**props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props)}


_STR, _BOOL, _INT = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
_ROLE = "你是严谨的中文数据标注员。只根据给出的文字判断，不用自己的知识。"

_BRAND_SYS = _ROLE + """
任务：读一条大模型的回答，找出其中出现的品牌。
- brands：回答里出现的所有品牌，按第一次出现的先后排列，名字照抄原文。商场、电商平台、媒体、成分名、系列名、产品名都不算品牌。
- target_mentioned：回答有没有提到目标品牌。目标品牌的其他写法也算；名字碰巧相同但说的不是这个品牌，不算；只出现在「不算品牌的词」里，不算。
- target_name：回答里第一次提到目标品牌时用的写法，照抄 brands 里的那一项；没提到就写空字符串。"""

_REC_SYS = _ROLE + """
任务：判断回答对目标品牌的态度，三选一。
- recommend：把它作为首选、推荐、可以考虑的选项，或列进推荐名单。
- mentioned_only：只是提到、介绍、举例、做比较，没有推荐的意思。
- negative：明确不推荐、劝退，或总体评价是负面的。
有优点也有缺点但仍列为可选项，算 recommend。先写 evidence（照抄原文里最能说明态度的一句），再给 category。"""

_CLAIM_SYS = _ROLE + """
任务：从回答里找出关于目标品牌或它的产品的事实性说法。
算：能查证真假的内容，例如价格、规格、成分、上市时间、产品名称、销售渠道、门店、具体功效。
不算：主观感受和泛泛夸奖（好用、性价比高、口碑好）、对别的品牌的描述、一般性科普、建议和问句。
要求：
- 一条只说一件事；一句话里有几件事就分成几条。
- span 必须一字不差照抄回答原文里的连续片段，尽量短，但要能看出说的是什么。
- 没有就返回空数组。宁可少写，不要编。"""

_KEEP_SYS = _ROLE + """
任务：下面是从回答里划出的片段。逐条判断它是不是关于目标品牌（或它的产品）的、能查证真假的事实性说法。
主观感受、泛泛夸奖、说的是别的品牌、一般性科普，都不是。"""

_VERDICT_SYS = _ROLE + """
任务：逐条对照品牌事实库，判断回答里的说法。只能依据给出的事实，不用自己的知识。
- supported：事实库里有内容和它一致。
- contradicted：事实库里有明确相反的内容，并且说的是同一个产品的同一件事。
- unverified：事实库里没有可以比对的内容。拿不准一律选这个。
注意：
- 产品不同、属性不同、单位不同，都不能算矛盾，选 unverified。
- 说了事实库里没有的产品，选 unverified；只有事实库写明产品清单「完整」时才能判 contradicted。
- 事实库里关于其他品牌的内容，不能拿来判断目标品牌。
- 事实库写明是以前的值（以前、上市时、某年某月之前），片段却当成现在的来说，选 contradicted，error_type 写 outdated；片段自己说清楚是以前的，才算 supported。
每条先写 reason（一句话，指出用了哪条事实、比的是什么），再写 fact_id（没有就写空字符串）、verdict。
contradicted 时写 error_type：factual 数值或属性不对；outdated 旧信息；confusion 把别家或别的产品的信息安过来；overclaim 夸大功效；bad_comparison 比较不成立；fabricated 产品或数据不存在。其他情况写空字符串。
time_sensitive：说的是价格、促销、库存，写 true，否则 false。"""


def _target(item: dict[str, Any]) -> str:
    m = item.get("brand_match") or {}
    others = [w for w in (m.get("names") or []) + (m.get("aliases") or []) if w != item["brand"]]
    lines = [f"目标品牌：{item['brand']}"]
    if others:
        lines.append("其他写法：" + "、".join(dict.fromkeys(others)))
    if m.get("exclude"):
        lines.append("不算品牌的词：" + "、".join(m["exclude"]))
    return "\n".join(lines)


def _read(item: dict[str, Any]) -> str:
    return f"{_target(item)}\n\n用户的问题：{item.get('question', '')}\n\n回答全文：\n{item['answer']}"


def locate(answer: str, span: str, start_from: int = 0) -> tuple[int, int] | None:
    """片段在原文里的位置。模型常改动空白和 Markdown 星号，所以比对时忽略它们，返回的仍是原文位置。"""
    span = span.strip()
    at = answer.find(span, start_from) if span else -1
    if at >= 0:
        return at, at + len(span)
    keep = [i for i, ch in enumerate(answer) if i >= start_from and not (ch.isspace() or ch in "*`_#|")]
    want = re.sub(r"[\s*`_#|]", "", span)
    at = "".join(answer[i] for i in keep).find(want) if want else -1
    return (keep[at], keep[at + len(want) - 1] + 1) if at >= 0 else None


def label_basics(chat: Chat, item: dict[str, Any]) -> dict[str, Any]:
    """提及、位次、推荐。"""
    out = chat(_BRAND_SYS, _read(item), _obj(brands={"type": "array", "items": _STR},
                                             target_mentioned=_BOOL, target_name=_STR))
    if not out["target_mentioned"]:
        return {"mentioned": False, "recommend": None, "rank": None}
    brands = [b for b in dict.fromkeys(b.strip() for b in out["brands"]) if b and b in item["answer"]]
    brands.sort(key=item["answer"].index)  # 顺序以原文为准，不靠模型排
    name = out["target_name"].strip()
    rank = brands.index(name) + 1 if name in brands and len(brands) > 1 else None
    rec = chat(_REC_SYS, _read(item), _obj(evidence=_STR, category={"type": "string", "enum": list(CATEGORIES)}))
    return {"mentioned": True, "recommend": rec["category"], "rank": rank}


def find_claims(chat: Chat, item: dict[str, Any]) -> list[tuple[int, int]]:
    out = chat(_CLAIM_SYS, _read(item), _obj(claims={"type": "array", "items": _obj(span=_STR)}))
    spots = (locate(item["answer"], c["span"]) for c in out["claims"])
    return sorted({s for s in spots if s})


def _numbered(item: dict[str, Any], spans: list[tuple[int, int]], base: int) -> str:
    rows = []
    for i, (a, b) in enumerate(spans, base):
        around = item["answer"][max(0, a - 60):b + 30].replace("\n", " ")
        rows.append(f"{i}. 片段：「{item['answer'][a:b]}」\n   前后文：…{around}…")
    return "\n".join(rows)


def _in_chunks(chat: Chat, system: str, head: str, item: dict[str, Any], spans: list[tuple[int, int]],
               fields: dict[str, Any]) -> list[dict[str, Any] | None]:
    """分批逐条提问；模型漏答的那条返回 None。"""
    out: list[dict[str, Any] | None] = [None] * len(spans)
    for at in range(0, len(spans), CHUNK):
        part = spans[at:at + CHUNK]
        res = chat(system, f"{head}\n\n要判断的片段：\n{_numbered(item, part, at + 1)}",
                   _obj(results={"type": "array", "items": _obj(no=_INT, **fields)}))
        for r in res["results"]:
            if at < r["no"] <= at + len(part):
                out[r["no"] - 1] = r
    return out


def keep_claims(chat: Chat, item: dict[str, Any], spans: list[tuple[int, int]]) -> list[bool]:
    res = _in_chunks(chat, _KEEP_SYS, _target(item), item, spans, {"is_claim": _BOOL})
    return [bool(r and r["is_claim"]) for r in res]


def judge_claims(chat: Chat, item: dict[str, Any], spans: list[tuple[int, int]],
                 facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lines = []
    for f in facts:
        note = "（完整产品清单：" + "、".join(f["products"]) + "）" if f.get("product_list_complete") else ""
        lines.append(f"[{f['fact_id']}] {f.get('entity') or ''}：{f['fact']}{note}")
    head = f"{_target(item)}\n\n品牌事实库：\n" + ("\n".join(lines) or "（空）")
    ids = {f["fact_id"] for f in facts}
    out = []
    for r in _in_chunks(chat, _VERDICT_SYS, head, item, spans,
                        {"reason": _STR, "fact_id": _STR, "verdict": {"type": "string", "enum": list(VERDICTS)},
                         "error_type": _STR, "time_sensitive": _BOOL}):
        fid = r["fact_id"].strip("[] ") if r else ""  # 模型常把列表里的方括号一起抄回来
        ok = fid in ids
        verdict = r["verdict"] if r and (ok or r["verdict"] == "unverified") else "unverified"  # 说不出依据的不算
        out.append({"verdict": verdict, "fact_id": fid if ok and verdict != "unverified" else None,
                    # 判了矛盾又没说清是哪一种，归到最普通的「数值或属性不对」
                    "error_type": ((r["error_type"] if r["error_type"] in ERROR_TYPES else "factual")
                                   if verdict == "contradicted" else None),
                    "time_sensitive": bool(r and r["time_sensitive"])})
    return out


def _overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    """重叠超过较短一段的一半，算同一条。"""
    return min(a[1], b[1]) - max(a[0], b[0]) > min(a[1] - a[0], b[1] - b[0]) / 2


def merge_spans(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out = list(a)
    out += [s for s in b if not any(_overlap(s, x) for x in out)]
    return sorted(out)


def label_item(item: dict[str, Any], facts: list[dict[str, Any]], chats: dict[str, Chat]) -> dict[str, dict[str, Any]]:
    """返回 {模型名: K2}。两个模型找到的说法合在一起，各自逐条判断，这样两份答案能逐条比。"""
    out = {n: {**label_basics(c, item), "facts": []} for n, c in chats.items()}
    if not any(x["mentioned"] for x in out.values()):
        return out
    spans: list[tuple[int, int]] = []
    for c in chats.values():
        spans = merge_spans(spans, find_claims(c, item))
    for n, c in chats.items():
        if not spans or not out[n]["mentioned"]:
            continue
        keep, verdicts = keep_claims(c, item, spans), judge_claims(c, item, spans, facts)
        out[n]["facts"] = [{"span": item["answer"][s:e], "start": s, "end": e, **v}
                           for (s, e), ok, v in zip(spans, keep, verdicts) if ok]
    return out


# ---------- 摘事实、审事实 ----------
# 错的、残缺的事实会把对的回答判成错，所以摘出来的都要两个模型对着原文审一遍。

CHECKS = ("grounded", "specific", "clear_subject")
FACT_TYPES = ("spec", "price", "feature", "claim")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")

_EXTRACT_SYS = _ROLE + """
任务：从一段品牌资料里摘出事实，以后用来核对别人说的话对不对。
- 只摘目标品牌自己的情况：成分、规格、容量、价格、功能、适用人群、产品名称、成立时间、公司、产地、资质、销售渠道。别家品牌的不摘。
- 每条只说一件事，写成完整的一句话，写明是哪个品牌或哪个产品，不用「它」「该产品」「本品」。
- 数字、单位、名称、限定条件照原文写，不概括，不推算，不补充。
- 口号、愿景、形容词、营销目标、预算、内部计划、写作要求都不摘。
- quote：照抄原文里能支持这一条的那句话，一个字都不要改。
- fact_type：spec 成分规格；price 价格促销；feature 功能特点；claim 其他。
没有可摘的，facts 返回空列表。"""

_FACT_SYS = _ROLE + """
任务：下面每一条「事实」都是从品牌资料里摘出来的，要用它核对别人说的话对不对。逐条回答：
- grounded：原文里有依据，数字、名称、单位、适用条件都和原文一致，没有漏掉会改变意思的限定（例如「部分产品」「2025 年以前」）。
- specific：说的是能核对的具体内容，例如成分、规格、价格、时间、地点、资质、功能，而且句子是完整的。口号、愿景、形容、写作要求、目标客户描述、内部计划都不算。
- clear_subject：不看原文，只看品牌名和这条事实，也知道说的是哪个品牌或哪个产品，而且说的是这个品牌自己，不是别家。
每条先写 reason（一句话），再逐项写 true 或 false。拿不准写 false。"""


def review_facts(entity: str, facts: list[str], source: str, chats: dict[str, Chat]) -> list[dict[str, Any]]:
    """每条返回 {"keep": 两个模型三项都通过, "each": {模型名: 各项结论}}。漏答的算没通过。"""
    out: list[dict[str, Any]] = [{"keep": False, "each": {}} for _ in facts]
    schema = _obj(results={"type": "array", "items": _obj(no=_INT, reason=_STR, **dict.fromkeys(CHECKS, _BOOL))})
    for at in range(0, len(facts), CHUNK):
        part = facts[at:at + CHUNK]
        rows = "\n".join(f"{i}. {f}" for i, f in enumerate(part, at + 1))
        ask = f"品牌：{entity}\n\n资料原文：\n{source}\n\n要审的事实：\n{rows}"
        for name, chat in chats.items():
            for r in chat(_FACT_SYS, ask, schema)["results"]:
                if at < r["no"] <= at + len(part):
                    out[r["no"] - 1]["each"][name] = {k: r[k] for k in ("reason", *CHECKS)}
    for r in out:
        r["keep"] = len(r["each"]) == len(chats) and all(e[k] for e in r["each"].values() for k in CHECKS)
    return out


def _same_fact(a: str, b: str) -> bool:
    return (set(_NUMBER.findall(a)) == set(_NUMBER.findall(b))
            and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.7)


def extract_facts(chunk: dict[str, Any], chats: dict[str, Chat]) -> list[dict[str, Any]]:
    """chunk 带 entity、text。两个模型各摘一遍合在一起，再互相审。返回 [{fact, fact_type, quote, keep, each}]。"""
    found: list[dict[str, Any]] = []
    item = _obj(fact=_STR, quote=_STR, fact_type={"type": "string", "enum": list(FACT_TYPES)})
    ask = f"目标品牌：{chunk['entity']}\n\n资料原文：\n{chunk['text']}"
    for chat in chats.values():
        for f in chat(_EXTRACT_SYS, ask, _obj(facts={"type": "array", "items": item}))["facts"]:
            fact, at = f["fact"].strip(), locate(chunk["text"], f["quote"])
            # 引文和数字都要真的在原文里，防止模型编
            if not fact or not at or not set(_NUMBER.findall(fact)) <= set(_NUMBER.findall(chunk["text"])):
                continue
            if not any(_same_fact(fact, x["fact"]) for x in found):
                found.append({"fact": fact, "fact_type": f["fact_type"], "quote": chunk["text"][at[0]:at[1]]})
    return [{**f, **r} for f, r in zip(found, review_facts(chunk["entity"], [f["fact"] for f in found], chunk["text"], chats))]
