"""r4 打分引擎（现行 r4.2；ADR-001/002、docs/04 §3）。

维度：mention 0.35 / rank_pr 0.25（PR=1/log2(rank+1)）/ recommend 0.25（rubric rs1）/ acc 0.15。
总分 = Σ(参与维度×权重)/Σ(参与维度权重)（ACC 跳过时分母 0.85）。
受控 LLM 只产出中间量（品牌名单/事实点/推荐档位）；分值与数值判定恒为规则。
r4.1：未提及目标品牌时推荐分记 0（r4 误记 neutral 0.2），且不再调用 LLM 分档。
r4.2：剔除词对提及判定生效（此前只用于品牌名单）；品牌配置改动后重新判定。
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timezone
from typing import Any

from .lexicon import (ACC_CATEGORY_KEYWORDS, ACC_EXCLUSIVE, RUBRIC_VERSION,
                      RS_CATEGORY_SCORES, RS_NOT_MENTIONED, recommend_by_lexicon)
from ..collector.platforms import CHANNELS
from ..utils.product_match import find_mentions, match_key
from .r1 import TraceabilityError, _check_traceability

RULE_VERSION = "r4.2"

MAX_SPANS = 20  # 快照上最多留多少个命中片段

WEIGHTS: dict[str, float] = {"mention": 0.35, "rank_pr": 0.25, "recommend": 0.25, "acc": 0.15}

_RUBRIC_SYSTEM = (
    "你是品牌推荐度分档器。按固定 rubric 对回答中目标品牌的推荐程度输出 JSON：\n"
    '{"category": "first|recommend|backup|neutral|negative", "basis": 回答原文中的依据片段}\n'
    "first=被作为首选/首推；recommend=被推荐但非首位；backup=列为备选/可考虑；"
    "negative=被负面评价或劝退；neutral=仅中性提及。\n"
    "basis 必须是回答原文逐字片段；只输出 JSON。"
)


def _num_tokens(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def _text_overlap(a: str, b: str) -> bool:
    """无数字锚点时的规则匹配：存在公共 ≥4 字连续片段即视为同事实。"""
    for i in range(len(a) - 3):
        if a[i:i + 4] in b:
            return True
    return False


def _squeeze(text: str) -> str:
    """去所有空白：OCR 条常见「2 0 1 3 年」「诞 生 于」隔空排版，归一后才可比对。"""
    return re.sub(r"\s+", "", text)


def _brand_relevant(fact_text: str, brand_words: list[str]) -> bool:
    """事实条目是否提及目标品牌（写法/别名任一，去空白比对）。"""
    if not brand_words:
        return True
    s = _squeeze(fact_text)
    return any(w and _squeeze(w) in s for w in brand_words)


def _category_cands(cat: str, fact_entries: list[dict[str, Any]],
                    brand_words: list[str]) -> list[dict[str, Any]]:
    """类目候选：排他类只认提及目标品牌的条目——集团库含完美日记/EVE LOM 等
    兄弟品牌，拿他品牌唯一值判排他类目会产生假 contradicted；品牌专属条目不存在时
    宁缺毋滥（落 unverified→pending 补库）。非排他类沿用全部候选（未命中只落
    unverified，无假 contradicted 风险）。"""
    kws = ACC_CATEGORY_KEYWORDS.get(cat, [])
    cands = [e for e in fact_entries if any(k in str(e.get("fact", "")) for k in kws)]
    if cat in ACC_EXCLUSIVE and brand_words:
        return [e for e in cands if _brand_relevant(str(e.get("fact", "")), brand_words)]
    return cands


def _judge_fact(fact: dict[str, str], fact_entries: list[dict[str, Any]],
                brand_words: list[str] | None = None) -> str:
    """三值判定（规则）：supported / contradicted / unverified。候选限同类目且提及目标品牌。"""
    cat, claim = fact["category"], fact["claim"]
    cands = _category_cands(cat, fact_entries, brand_words or [])
    if not cands:
        return "unverified"
    nums = _num_tokens(claim)
    claim_ns = _squeeze(claim)
    for e in cands:
        txt = str(e.get("fact", ""))
        txt_ns = _squeeze(txt)
        if nums & (_num_tokens(txt) | _num_tokens(txt_ns)) or (not nums and _text_overlap(claim_ns, txt_ns)):
            return "supported"
    return "contradicted" if cat in ACC_EXCLUSIVE else "unverified"


def _sample_flag(snapshot_id: Any) -> bool:
    return int(hashlib.sha1(str(snapshot_id).encode()).hexdigest(), 16) % 10 == 0


def _pr(rank: int) -> float:
    return round(1.0 / math.log2(rank + 1), 4)


def _brand_in_order(brand_words: list[str], order: list[str]) -> int:
    """目标品牌在名单中的位次（1 起；0=不在）。允许中英文包含式匹配（含别名族）。"""
    for i, b in enumerate(order):
        for w in brand_words:
            if b == w or w in b or b in w:
                return i + 1
    return 0


def _brand_variants(brand_word: str, brand_match: dict[str, Any] | None) -> list[str]:
    """目标品牌写法集合：产品名 + match.names/aliases（去重，含产品名本身）。"""
    words = [brand_word]
    if brand_match:
        words += [str(w) for w in (brand_match.get("names") or []) if w]
        words += [str(w) for w in (brand_match.get("aliases") or []) if w]
    seen: list[str] = []
    for w in words:
        if w and w not in seen:
            seen.append(w)
    return seen


def score_snapshot(snapshot: dict[str, Any], brand_word: str,
                   fact_entries: list[dict[str, Any]] | None = None,
                   llm_enabled: bool = True,
                   brand_match: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """返回 (scores 文档, acc 待补事实列表, 快照回写字段)。缺追溯字段作废（TraceabilityError）。

    brand_match（B3 产品即品牌）：{names, aliases, exclude}；缺省退化为只用 brand_word。
    """
    _check_traceability(snapshot)
    if snapshot.get("collect_path") not in CHANNELS or not snapshot.get("scoring_eligible", False):
        raise ValueError("通道不明或 scoring_eligible=false 的快照禁止进入评分（A-04）")

    from ..config import get_settings
    from ..llm.client import LLMError, complete_json
    llm_on = bool(llm_enabled and get_settings().llm_base_url)
    answer: str = snapshot["raw_answer_full"]
    fact_entries = fact_entries or []
    dims: dict[str, Any] = {}
    variants = _brand_variants(brand_word, brand_match)
    aliases = [w for w in variants if w != brand_word]
    exclude_words = [str(w) for w in ((brand_match or {}).get("exclude") or []) if w]

    # ---- mention（负面提及也计；别名族任一命中；落在剔除词内部的不算）----
    spans = find_mentions(answer, variants, exclude_words)
    mentioned = bool(spans)
    hit = spans[0]["text"] if spans else None
    if spans:
        at = spans[0]["start"]
        where = f"，共 {len(spans)} 处，首处「…{_squeeze(answer[max(0, at - 10):at + len(hit) + 10])}…」"
    else:
        where = ""
    dims["mention"] = {"score": 1.0 if mentioned else 0.0, "weight": WEIGHTS["mention"],
                       "evidence": f"答案{'含' if mentioned else '不含'}目标品牌「{hit or variants[0]}」{where}"}

    # ---- 单次受控抽取：品牌名单 + 事实点 ----
    brands: list[str] = []
    facts: list[dict[str, str]] = []
    extract_ok = False
    if llm_on and mentioned:
        try:
            from .extract import extract_from_answer
            out = extract_from_answer(answer, brand_word, aliases=aliases,
                                      exclude_words=exclude_words)
            brands, facts = out["brands"], out["facts"]
            extract_ok = True
        except LLMError:
            extract_ok = False

    # ---- rank_pr ----
    if not mentioned:
        dims["rank_pr"] = {"score": 0.0, "weight": WEIGHTS["rank_pr"], "rank": 0,
                           "rank_method": "llm_extract" if extract_ok else "brand_only",
                           "order": brands, "evidence": f"未提及目标品牌「{brand_word}」，位次分=0"}
    else:
        rank = _brand_in_order(variants, brands) if extract_ok else 0
        if extract_ok and rank == 0:
            extract_ok = False  # 名单缺目标品牌 → 退化
        if extract_ok:
            dims["rank_pr"] = {"score": _pr(rank), "weight": WEIGHTS["rank_pr"], "rank": rank,
                               "rank_method": "llm_extract", "order": brands,
                               "evidence": f"答案品牌出现顺序={brands}，'{brand_word}'位次={rank}，PR=1/log2({rank}+1)={_pr(rank)}"}
        else:
            dims["rank_pr"] = {"score": _pr(1), "weight": WEIGHTS["rank_pr"], "rank": 1,
                               "rank_method": "brand_only", "order": [hit or brand_word],
                               "evidence": f"抽取不可用/名单缺目标品牌，退化只计目标品牌位次=1，PR=1/log2(2)=1.0"}

    # ---- recommend（固定 rubric 分档）----
    category, method, basis = "neutral", "lexicon_offline", ""
    if not mentioned:
        category, method, basis = RS_NOT_MENTIONED, "rule", "未提及目标品牌，推荐分=0"
    elif llm_on:
        try:
            out = complete_json(_RUBRIC_SYSTEM, f"目标品牌：{brand_word}\n\n回答原文：\n{answer}")
            cat = str(out.get("category", "")).strip()
            if cat in RS_CATEGORY_SCORES:
                category, method = cat, "llm_rubric"
                basis = str(out.get("basis", "")).strip()
                if basis not in answer:
                    basis = brand_word
        except LLMError:
            category, ev = recommend_by_lexicon(answer, variants, exclude_words)
            method, basis = "lexicon_fallback", ev
    else:
        category, basis = recommend_by_lexicon(answer, variants, exclude_words)
    dims["recommend"] = {"score": RS_CATEGORY_SCORES.get(category, 0.0), "weight": WEIGHTS["recommend"],
                         "category": category, "method": method, "rubric_version": RUBRIC_VERSION,
                         "evidence": (f"rubric({RUBRIC_VERSION}) 判 {category}（依据「{basis}」）"
                                      if method == "llm_rubric" else basis)}

    # ---- acc（LLM 抽点 + 规则三值判定；无点/全未核实→跳过该维）----
    acc_items: list[dict[str, str]] = []
    acc_pending: list[dict[str, Any]] = []
    acc_risk: list[dict[str, str]] = []
    n_sup = n_con = 0
    for f in facts:
        verdict = _judge_fact(f, fact_entries, variants)
        acc_items.append({**f, "verdict": verdict})
        if verdict == "supported":
            n_sup += 1
        elif verdict == "contradicted":
            n_con += 1
            acc_risk.append({"category": f["category"], "claim": f["claim"], "span": f["span"]})
        elif not _category_cands(f["category"], fact_entries, variants):
            acc_pending.append({"entity": brand_word, "source": "acc",
                                "missing_desc": f"ACC 未核实：回答称「{f['claim']}」，知识库缺「{f['category']}」类条目"})
    if (n_sup + n_con) > 0:
        dims["acc"] = {"score": round(n_sup / (n_sup + n_con), 4), "weight": WEIGHTS["acc"],
                       "evidence": f"事实点 {len(acc_items)} 条：支持{n_sup}/反驳{n_con}/未核实{len(acc_items)-n_sup-n_con}"}

    # ---- 总分：参与维度归一化 ----
    wsum = sum(d["weight"] for d in dims.values())
    total = round(sum(d["score"] * d["weight"] for d in dims.values()) / wsum, 4)

    doc: dict[str, Any] = {
        "snapshot_id": snapshot.get("_id"),
        "question_id": snapshot.get("question_id"),
        "product_id": snapshot.get("product_id"),
        "platform": snapshot.get("platform"),
        "rule_version": RULE_VERSION,
        "brand_word": brand_word,
        "match_key": match_key(variants, exclude_words),
        "llm_mode": "on" if llm_on else "off",
        "dimensions": dims,
        "acc_items": acc_items,
        "total_score": total,
        "sample_flag": _sample_flag(snapshot.get("_id")),
        "computed_at": datetime.now(timezone.utc),
    }
    if acc_risk:
        doc["acc_risk"] = acc_risk

    # 没提到也要回写：品牌配置改动后，旧的「提到了」必须能改回来
    writeback: dict[str, Any] = {"recommend": category, "recommend_method": method,
                                 "mentions_brand": mentioned, "mention_spans": spans[:MAX_SPANS],
                                 "brand_rank": dims["rank_pr"]["rank"] if mentioned else None}
    return doc, acc_pending, writeback
