"""规则打分引擎（rule_version=r1）。确定性规则，逐条可追溯到原始 answer。

铁律：打分用规则计算，不用模型打分。每个维度输出 score∈[0,1] + evidence。
词表（品牌检测/正负情感/绝对化）为 v1 启发式，配置化，待业务审定（附录 C）。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

RULE_VERSION = "r1"

# 品牌基准词（华为手机）
BRAND_BASELINE_WORD = "华为"

# 品牌检测列表（用于 rank 位次判定）。v1 默认，待你确认/补充（R-07 相关）。
BRAND_DETECTION_LIST = [
    "华为", "小米", "荣耀", "OPPO", "vivo", "苹果", "iPhone", "三星",
    "realme", "一加", "魅族", "努比亚", "中兴",
]

# 正/负情感词（v1 启发式，待审定）
POSITIVE_WORDS = ["好", "优秀", "推荐", "不错", "旗舰", "领先", "出色", "优质", "好评", "值得"]
NEGATIVE_WORDS = ["差", "缺点", "卡顿", "贵", "失望", "糟糕", "拉胯", "翻车", "不足", "短板"]

# 绝对化用语（广告法，v1 示例词表，待你提供/确认完整词表，附录 C）
ABSOLUTISM_WORDS = ["最好", "最佳", "第一", "唯一", "顶级", "极致", "绝对", "全网最低", "国家级", "百分百", "保证"]

# 维度权重（和=1.0，你已认可的口径）
WEIGHTS = {
    "mentioned": 0.25,
    "rank": 0.20,
    "sentiment": 0.15,
    "cited": 0.15,
    "completeness": 0.15,
    "absolutism_risk": 0.10,
}

# 可追溯必填字段（缺任一项该条作废，验收 B-01）
TRACEABILITY_FIELDS = [
    "raw_answer_full", "collected_at", "platform", "model_or_product_version", "collect_method",
]


class TraceabilityError(ValueError):
    """快照缺可追溯必填字段，该条作废。"""


def _check_traceability(snapshot: dict[str, Any]) -> None:
    missing = [f for f in TRACEABILITY_FIELDS if not snapshot.get(f)]
    if missing:
        raise TraceabilityError(f"快照缺可追溯字段 {missing}，该条作废（snapshot_id={snapshot.get('_id')}）")


def dim_mentioned(answer: str) -> tuple[float, str]:
    score = 1.0 if BRAND_BASELINE_WORD in answer else 0.0
    return score, f"答案{'含' if score else '不含'}品牌基准词'{BRAND_BASELINE_WORD}'"


def dim_rank(answer: str) -> tuple[float, str]:
    positions: list[tuple[int, str]] = []
    for b in BRAND_DETECTION_LIST:
        idx = answer.find(b)
        if idx != -1:
            positions.append((idx, b))
    if not positions:
        return 0.0, "答案未检测到任何手机品牌"
    positions.sort(key=lambda x: x[0])
    order = [b for _, b in positions]
    if BRAND_BASELINE_WORD not in order:
        return 0.0, f"品牌提及顺序={order}，未含'{BRAND_BASELINE_WORD}'"
    rank = order.index(BRAND_BASELINE_WORD) + 1
    score = {1: 1.0, 2: 0.75, 3: 0.5}.get(rank, 0.25)
    return score, f"品牌提及顺序={order}，'{BRAND_BASELINE_WORD}'位次={rank}"


def dim_sentiment(answer: str) -> tuple[float, str]:
    pos = [w for w in POSITIVE_WORDS if w in answer]
    neg = [w for w in NEGATIVE_WORDS if w in answer]
    if len(pos) > len(neg):
        return 1.0, f"正面词{pos} 多于 负面词{neg}"
    if len(neg) > len(pos):
        return 0.0, f"负面词{neg} 多于 正面词{pos}"
    return 0.5, f"正负相当 正{pos} 负{neg}"


def dim_cited(cited_urls: list | None) -> tuple[float, str]:
    n = len(cited_urls or [])
    return (1.0 if n else 0.0), f"cited_urls 数量={n}"


def dim_completeness(answer: str) -> tuple[float, str]:
    length_score = min(1.0, len(answer) / 500)
    markers = ["\n", "1.", "2.", "3.", "- ", "•", "首先", "其次", "最后"]
    has_structure = 1.0 if any(m in answer for m in markers) else 0.0
    score = length_score * 0.5 + has_structure * 0.5
    return round(score, 3), f"len={len(answer)}, 结构化={has_structure}"


def dim_absolutism_risk(answer: str) -> tuple[float, str]:
    hits = [w for w in ABSOLUTISM_WORDS if w in answer]
    if not hits:
        return 1.0, "未命中绝对化用语"
    if len(hits) <= 2:
        return 0.5, f"命中绝对化用语 {hits}"
    return 0.0, f"命中绝对化用语 {hits}（>2）"


def score_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """对单条 eval_snapshot 规则打分，返回 scores 文档（含追溯链）。"""
    _check_traceability(snapshot)
    if snapshot.get("collect_path") != "c_web" or not snapshot.get("scoring_eligible", False):
        raise ValueError("非 c_web 或 scoring_eligible=false 的快照禁止进入评分（A-04）")

    answer: str = snapshot["raw_answer_full"]
    dims: dict[str, Any] = {}
    for name, fn in [
        ("mentioned", lambda: dim_mentioned(answer)),
        ("rank", lambda: dim_rank(answer)),
        ("sentiment", lambda: dim_sentiment(answer)),
        ("cited", lambda: dim_cited(snapshot.get("cited_urls"))),
        ("completeness", lambda: dim_completeness(answer)),
        ("absolutism_risk", lambda: dim_absolutism_risk(answer)),
    ]:
        score, evidence = fn()
        dims[name] = {"score": score, "weight": WEIGHTS[name], "evidence": evidence}

    total = round(sum(d["score"] * d["weight"] for d in dims.values()), 4)
    return {
        "snapshot_id": snapshot.get("_id"),
        "question_id": snapshot.get("question_id"),
        "platform": snapshot.get("platform"),
        "rule_version": RULE_VERSION,
        "dimensions": dims,
        "total_score": total,
        "computed_at": datetime.now(timezone.utc),
    }