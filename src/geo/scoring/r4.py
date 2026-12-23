"""r4 打分引擎（现行 r4.8；ADR-001/002、docs/04 §3）。

维度：mention 0.35 / rank_pr 0.25（PR=1/log2(rank+1)）/ recommend 0.25（rubric rs2）/ acc 0.15。
总分 = Σ(参与维度×权重)/Σ(参与维度权重)。没测到的维度不出现在 dimensions 里，不当 0 分也不当满分。
受控 LLM 只产出中间量（品牌名单/事实点/推荐档位/文字类说法的对照结论）；分值与数值判定恒为规则。
r4.1：未提及目标品牌时推荐分记 0（r4 误记 neutral 0.2），且不再调用 LLM 分档。
r4.2：剔除词对提及判定生效（此前只用于品牌名单）；品牌配置改动后重新判定。
r4.3：名单没抽到或缺目标品牌时位次记「没测到」（此前记第 1 位）；词表兜底只看说目标品牌的话、否定先判；
      事实点改为逐项比较（claims.py），主体、属性、单位都对上才比数值，拿不准记查不到。
r4.4：事实可以有有效期，按回答采集那天（北京时间）判；对得上过期的旧值、又有新值时判矛盾，错误类型记「过时」。
r4.5：拆不成要点的说法，再和资料逐句对照（sentences.py），不认识的行业和参数也能比；带条件的说法不下结论，屏幕尺寸、功率等规格不同的价格不再互相比。
r4.6：英文写法不分大小写；推荐分档升为 rs2；规则说不准有没有某个产品时，完整的产品清单总会给模型看。
r4.7：抽取说明写清每类包含什么；片段对原文时不看空格和 Markdown 符号，给了说法却一条都用不了、判到一半模型服务断了，都记没测到；
      退回的原文片段没说是谁时不判；产品简称和全名算同一个产品，拿不准仍判查不到。
r4.8：按意图层配置 MR/PR/RS/ACC 权重；N/A 不进入归一化，核心指标缺失时标记 insufficient_data；
      F 层单独作为常识基线，不进入品牌综合分。分层配置见 scoring/layers.py。
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
from dataclasses import asdict
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from . import extract
from .claims import UNVERIFIED, Verdict, claim_llm_on, judge_claim, to_day
from .extract_steps import claim_mode, extract_claims
from .lexicon import (ACC_CATEGORY_KEYWORDS, ACC_EXCLUSIVE, RUBRIC_VERSION,
                      RS_CATEGORY_SCORES, RS_NOT_MENTIONED, recommend_by_lexicon)
from .layers import layer_config, normalize_layer_score
from ..collector.platforms import CHANNELS
from ..llm.client import LLMError, llm_conf, service_failures
from ..utils.product_match import find_mentions, match_key
from .r1 import TraceabilityError, _check_traceability

log = logging.getLogger(__name__)

RULE_VERSION = "r4.8"

MAX_SPANS = 20  # 快照上最多留多少个命中片段
NAMELESS = "模型写的说法和回答对不上，原文这一段又没说是谁"  # 这样的说法没有拿去判，复核队列靠这句话认出来

WEIGHTS: dict[str, float] = {"mention": 0.35, "rank_pr": 0.25, "recommend": 0.25, "acc": 0.15}

_RUBRIC_SYSTEM = (
    "你是品牌推荐度分档器。看回答对目标品牌是什么态度，按固定标准分一档，只输出 JSON：\n"
    '{"basis": 回答里最能说明态度的一段原文, "category": "first|recommend|backup|neutral|negative"}\n'
    "- first：把目标品牌作为首选、首推。\n"
    "- recommend：明确推荐目标品牌，或把它列进推荐名单，但不是首选。\n"
    "- backup：说目标品牌可以考虑，或作为备选。\n"
    "- neutral：提到了，但没有让人选它的意思。用户问的就是这个品牌，回答只介绍它的成分、价格、规格、购买渠道、用法，"
    "算 neutral；只拿它和别的品牌比较，或者举例，也算 neutral。\n"
    "- negative：不推荐、劝退，或总体评价是负面的。\n"
    "只说优点不等于推荐。回答转述别人的看法、自己并不同意时，按回答自己的态度分。\n"
    "basis 必须是回答原文逐字片段。"
)


def _squeeze(text: str) -> str:
    """去所有空白：OCR 条常见「2 0 1 3 年」「诞 生 于」隔空排版，归一后才可比对。"""
    return re.sub(r"\s+", "", text)


def _brand_relevant(fact_text: str, brand_words: list[str]) -> bool:
    """事实条目是否提及目标品牌（写法/别名任一，去空白比对）。"""
    if not brand_words:
        return True
    s = _squeeze(fact_text).lower()
    return any(w and _squeeze(w).lower() in s for w in brand_words)


def _category_cands(cat: str, fact_entries: list[dict[str, Any]],
                    brand_words: list[str]) -> list[dict[str, Any]]:
    """库里有没有这一类的条目，没有就进待补事实。排他类只认提及目标品牌的条目：
    集团库里兄弟品牌的价格、成立年份补不了目标品牌的缺。"""
    kws = ACC_CATEGORY_KEYWORDS.get(cat, [])
    cands = [e for e in fact_entries if any(k in str(e.get("fact", "")) for k in kws)]
    if cat in ACC_EXCLUSIVE and brand_words:
        return [e for e in cands if _brand_relevant(str(e.get("fact", "")), brand_words)]
    return cands



def _sample_flag(snapshot_id: Any) -> bool:
    return int(hashlib.sha1(str(snapshot_id).encode()).hexdigest(), 16) % 10 == 0


def _pr(rank: int) -> float:
    return round(1.0 / math.log2(rank + 1), 4)


def _brand_in_order(brand_words: list[str], order: list[str]) -> int:
    """目标品牌在名单中的位次（1 起；0=不在）。允许中英文包含式匹配（含别名族）。"""
    words = [w.lower() for w in brand_words]
    for i, b in enumerate(order):
        if any(w in b.lower() or b.lower() in w for w in words):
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


@lru_cache
def _say_rules_only() -> None:
    """一个进程只说一次，考试时和服务日志里都看得到。"""
    log.warning("文字类说法没有交给模型对照品牌资料，只用规则判。开关是 GEO_CLAIM_LLM，没填时只有本机和内网的模型才用")


def score_snapshot(snapshot: dict[str, Any], brand_word: str,
                   fact_entries: list[dict[str, Any]] | None = None,
                   llm_enabled: bool = True,
                   brand_match: dict[str, Any] | None = None,
                   intent_layer: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """返回 (scores 文档, acc 待补事实列表, 快照回写字段)。缺追溯字段作废（TraceabilityError）。

    brand_match（B3 产品即品牌）：{names, aliases, exclude}；缺省退化为只用 brand_word。
    intent_layer 缺省时保留原全局权重，便于历史调用兼容。
    """
    _check_traceability(snapshot)
    if snapshot.get("collect_path") not in CHANNELS or not snapshot.get("scoring_eligible", False):
        raise ValueError("通道不明或 scoring_eligible=false 的快照禁止进入评分（A-04）")

    cfg = layer_config(intent_layer)
    weights = cfg["weights"]
    na_metrics = cfg["na_metrics"]

    def make_dim(metric: str, score: float, **kwargs: Any) -> dict[str, Any]:
        return {
            "score": score,
            "weight": weights.get(metric, 0.0),
            "status": "n/a" if metric in na_metrics else "ok",
            **kwargs,
        }

    base = llm_conf()[0] if llm_enabled else ""
    llm_on = bool(base)
    claim_llm = claim_llm_on(base) and llm_on
    if llm_on and not claim_llm:
        _say_rules_only()
    down_before = service_failures()[0]
    mode = claim_mode()  # 在读过 .env 之后取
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
    dims["mention"] = make_dim("mention", 1.0 if mentioned else 0.0,
                               evidence=f"答案{'含' if mentioned else '不含'}目标品牌「{hit or variants[0]}」{where}")

    # ---- 受控抽取：品牌名单 + 事实点（事实点可换成三步抽取）----
    brands: list[str] = []
    facts: list[dict[str, str]] = []
    facts_ok = not mentioned  # 没提到品牌就没有要抽的事实，不算没测到
    products = sorted({str(p) for e in fact_entries for p in e.get("products") or []})
    if llm_on and mentioned:
        try:
            out = extract.extract_from_answer(answer, brand_word, aliases=aliases,
                                              exclude_words=exclude_words)
            brands = out["brands"]
            if mode == "single":
                facts, facts_ok = out["facts"] or [], out["facts"] is not None
        except LLMError:
            pass
        if mode != "single":
            try:
                facts, facts_ok = extract_claims(answer, variants, products, mode=mode, exclude=exclude_words), True
            except LLMError:
                pass

    # ---- rank_pr：没测到就不放这一维，不能补一个位次 ----
    rank = _brand_in_order(variants, brands)
    if not mentioned:
        dims["rank_pr"] = make_dim("rank_pr", 0.0, rank=0, rank_method="rule",
                                   order=[], evidence=f"未提及目标品牌「{brand_word}」，位次分=0")
    elif rank:
        dims["rank_pr"] = make_dim("rank_pr", _pr(rank), rank=rank,
                                   rank_method="llm_extract", order=brands,
                                   evidence=f"答案品牌出现顺序={brands}，'{brand_word}'位次={rank}，PR=1/log2({rank}+1)={_pr(rank)}")

    # ---- recommend（固定 rubric 分档）：模型和词表都读不出来时，不放这一维 ----
    if not mentioned:
        category, method, basis = RS_NOT_MENTIONED, "rule", "未提及目标品牌，推荐分=0"
    else:
        category, basis = recommend_by_lexicon(answer, variants, exclude_words)
        method = "lexicon_offline"
        if llm_on:
            method = "lexicon_fallback"
            try:
                out = extract.ask_json(_RUBRIC_SYSTEM, f"目标品牌：{brand_word}\n\n回答原文：\n{answer}")
                cat = str(out.get("category", "")).strip()
                if cat in RS_CATEGORY_SCORES:
                    category, method = cat, "llm_rubric"
                    basis = str(out.get("basis", "")).strip()
                    if basis not in answer:
                        basis = brand_word
            except LLMError:
                pass
    if category:
        dims["recommend"] = make_dim("recommend", RS_CATEGORY_SCORES.get(category, 0.0),
                                     category=category, method=method, rubric_version=RUBRIC_VERSION,
                                     evidence=(f"rubric({RUBRIC_VERSION}) 判 {category}（依据「{basis}」）"
                                               if method == "llm_rubric" else basis))

    # ---- acc（LLM 抽点 + 逐项比较；无点/全未核实→跳过该维）----
    acc_items: list[dict[str, Any]] = []
    acc_pending: list[dict[str, Any]] = []
    acc_risk: list[dict[str, str]] = []
    n_sup = n_con = 0
    asked_on = to_day(snapshot["collected_at"])
    failed_before = service_failures()
    for f in facts:
        if f.get("fallback") and not find_mentions(f["claim"], variants + products, exclude_words):
            # 「两百元」没说是谁的价格，拿去判会当成品牌的
            verdict = Verdict(UNVERIFIED, basis=NAMELESS)
        else:
            verdict = judge_claim(f["claim"], f["category"], fact_entries, variants,
                                  llm=extract.ask_json if claim_llm else None, day=asked_on)
        if service_failures() != failed_before:
            # 判到一半模型服务断了：判过的也不能单独出分，整条算没测到，恢复后重打
            facts_ok = False
            acc_items, acc_pending, acc_risk, n_sup, n_con = [], [], [], 0, 0
            break
        acc_items.append({**{k: f[k] for k in ("category", "claim", "span")}, **asdict(verdict)})
        if verdict.verdict == "supported":
            n_sup += 1
        elif verdict.verdict == "contradicted":
            n_con += 1
            acc_risk.append({"category": f["category"], "claim": f["claim"], "span": f["span"]})
        elif not _category_cands(f["category"], fact_entries, variants):
            acc_pending.append({"entity": brand_word, "source": "acc",
                                "missing_desc": f"ACC 未核实：回答称「{f['claim']}」，知识库缺「{f['category']}」类条目"})
    if (n_sup + n_con) > 0:
        dims["acc"] = make_dim("acc", round(n_sup / (n_sup + n_con), 4),
                               evidence=f"事实点 {len(acc_items)} 条：支持{n_sup}/反驳{n_con}/未核实{len(acc_items)-n_sup-n_con}")

    # ---- 分层权重、N/A 和核心指标覆盖校验 ----
    normalized = normalize_layer_score(dims, intent_layer)

    doc: dict[str, Any] = {
        "snapshot_id": snapshot.get("_id"),
        "question_id": snapshot.get("question_id"),
        "product_id": snapshot.get("product_id"),
        "platform": snapshot.get("platform"),
        "rule_version": RULE_VERSION,
        "brand_word": brand_word,
        "match_key": match_key(variants, exclude_words),
        "llm_mode": "on" if llm_on else "off",
        "claim_mode": mode,
        "claim_llm": "on" if claim_llm else "off",
        "intent_layer": intent_layer,
        "layer_weights": weights,
        "dimensions": dims,
        # N/A 表示该层不适用；unavailable 表示本应计算但没有得到有效结果
        "mention_status": "n/a" if "mention" in na_metrics else "ok",
        "rank_status": "n/a" if "rank_pr" in na_metrics else ("ok" if "rank_pr" in dims else "unavailable"),
        "recommend_status": "n/a" if "recommend" in na_metrics else ("ok" if "recommend" in dims else "unavailable"),
        "acc_status": "n/a" if "acc" in na_metrics else ("ok" if facts_ok else "unavailable"),
        "llm_down": service_failures()[0] > down_before,
        "acc_items": acc_items,
        "acc_risk": acc_risk,
        "total_score": normalized["total_score"],
        "layer_score": normalized["layer_score"],
        "score_scope": normalized["score_scope"],
        "score_status": normalized["score_status"],
        "coverage": normalized["coverage"],
        "core_missing": normalized["core_missing"],
        "sample_flag": _sample_flag(snapshot.get("_id")),
        "computed_at": datetime.now(timezone.utc),
    }

    # 没提到也要回写：品牌配置改动后，旧的「提到了」必须能改回来
    writeback: dict[str, Any] = {"recommend": category, "recommend_method": method if category else None,
                                 "mentions_brand": mentioned, "mention_spans": spans[:MAX_SPANS],
                                 "brand_rank": rank or None}
    return doc, acc_pending, writeback
