"""两个通道共用：一次提问的结果，以及把它存成快照。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pymongo.errors import DuplicateKeyError

from ..db import col
from ..scoring.r1 import dim_sentiment  # 只数褒贬词、不看说的是谁，仅留作参考；诊断和报表用打分写回的 recommend
from ..scoring.r4 import MAX_SPANS
from ..utils.product_match import brand_config, find_mentions
from ..utils.snapshots import MANUAL, ensure_snapshot_indexes, next_repeat_idx, strategy_of
from .platforms import WEB, channel_of


class CollectError(RuntimeError):
    """本题没采到可用回答：记为采集失败，不落快照。

    pause 有值表示再问也没用（没登录、密钥不对、被限流），整个任务要停下来等人处理。
    usage 是这次的用量：截断、被拦下的回答不能用，但对方照样收费。网页通道没有用量，记弹了几次验证码（captcha）。
    """

    def __init__(self, code: str, pause: str | None = None, usage: dict[str, Any] | None = None):
        super().__init__(code)
        self.pause = pause
        self.usage = usage or {}


@dataclass
class Answer:
    text: str
    model: str
    cited_urls: list[str] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)  # input_tokens / output_tokens / search_count；网页只有 captcha
    latency_s: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)
    cited_urls_status: str | None = None  # ok | unavailable（没拿到来源，不等于没有引用）
    screenshot_path: str | None = None
    search_state: str = "unknown"
    manual: dict[str, Any] = field(default_factory=dict)  # 人工录入的才有：collected_at（提问时间）、asked_by、imported_by、imported_at


def _parse_sentiment(evidence: str) -> str:
    if evidence.startswith("正面词"):
        return "positive"
    if evidence.startswith("负面词"):
        return "negative"
    return "neutral"


def save_answer(q: dict[str, Any], ans: Answer, platform: str, collect_round: int,
                repeat_idx: int | None = None, task_id: str | None = None) -> dict[str, Any]:
    """存一条快照并返回。空回答拒绝落库；同一个 task_id 只会存一条，先存的算数。"""
    if not (ans.text or "").strip():
        raise CollectError("empty_answer")
    product_id = q["product_id"]
    spans = find_mentions(ans.text, *brand_config(product_id))
    _, senti_ev = dim_sentiment(ans.text)
    channel = channel_of(platform)
    allocate_repeat = repeat_idx is None
    if allocate_repeat and task_id:
        repeat_idx = next_repeat_idx(q["question_id"], q["question_set_version"], platform,
                                    collect_round, product_id, collect_path=channel)
    snap = {
        "collect_path": channel,
        "scoring_eligible": True,
        "platform": platform,
        "model_or_product_version": ans.model,
        "question_id": q["question_id"],
        "question_set_version": q["question_set_version"],
        "raw_answer_full": ans.text,
        "collected_at": datetime.now(timezone.utc),
        "collect_method": "playwright_c_web" if channel == WEB else channel,
        "mentions_brand": bool(spans),
        "mention_spans": spans[:MAX_SPANS],
        "brand_rank": None,  # 位次由打分回写
        "sentiment": _parse_sentiment(senti_ev),
        "cited_urls": ans.cited_urls,
        "screenshot_path": ans.screenshot_path,
        "collect_round": collect_round,
        "repeat_idx": repeat_idx,
        "is_sample": False,
        "product_id": product_id,
    }
    snap["search_state"] = ans.search_state
    snap |= {"question_text": q.get("text"), "strategy": strategy_of(q)}  # 问的时候是什么样，题库以后改了也不影响
    if ans.cited_urls_status:
        snap["cited_urls_status"] = ans.cited_urls_status
    if ans.manual:
        snap |= {"collect_method": MANUAL, **ans.manual}
    if not task_id:
        # 独一无二的索引是最后一道防线；并发写入时重新分配 repeat_idx。
        for _attempt in range(3):
            ensure_snapshot_indexes()
            snap.pop("_id", None)
            if allocate_repeat:
                snap["repeat_idx"] = next_repeat_idx(
                    q["question_id"], q["question_set_version"], platform,
                    collect_round, product_id, collect_path=channel,
                )
            try:
                snap["_id"] = col("eval_snapshots").insert_one(snap).inserted_id
                return snap
            except DuplicateKeyError:
                if not allocate_repeat:
                    raise
        raise CollectError("repeat_idx_conflict")
    snap |= {"task_id": task_id, "usage": ans.usage, "latency_s": ans.latency_s}
    col("eval_snapshots").update_one({"task_id": task_id}, {"$setOnInsert": snap}, upsert=True)
    return col("eval_snapshots").find_one({"task_id": task_id})
