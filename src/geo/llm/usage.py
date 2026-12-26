"""模型花费：每次调用记一笔，按天、用途、品牌、模型加起来；到了每月上限就不再调用（docs/28 §10）。

单价和上限在「设置 › 公司和接口」里填，单位是元，单价按每百万 token。没填单价的，本机和内网的模型按 0 算，外面的模型算「不知道多少钱」，不猜。
只记次数、token 数和金额，不记问题和回答。
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

log = logging.getLogger(__name__)
BEIJING = timezone(timedelta(hours=8))

# 用途 -> (名称, 主模型调不通时能不能换备用的)
# 打分不换：同一轮里换了模型，分数就不能前后比。评论不换：读者写的话只能给本机或内网的模型看
PURPOSES: dict[str, tuple[str, bool]] = {
    "write": ("写稿", True), "try": ("试写", True), "patch": ("改页面", True), "cause": ("查没被引用的原因", True), "questions": ("出题", True),
    "ask": ("知识库问答", True), "assistant": ("后台助手", True), "score": ("打分", False), "reply": ("评论", False), "other": ("其他", False),
}
_now_doing: ContextVar[tuple[str, str | None]] = ContextVar("llm_purpose", default=("other", None))
_CJK = re.compile(r"[\u3000-\u9fff\uff00-\uffef]")


@contextmanager
def about(purpose: str, product_id: str | None = None) -> Iterator[None]:
    """这一段里调用模型是为了什么、为哪个品牌。"""
    if purpose not in PURPOSES:
        raise KeyError(purpose)
    token = _now_doing.set((purpose, product_id))
    try:
        yield
    finally:
        _now_doing.reset(token)


def doing() -> tuple[str, str | None]:
    return _now_doing.get()


def guess_tokens(text: str) -> int:
    """服务没有报用量时估一个，宁可估多：汉字一个算一个，别的三个字符算一个。"""
    wide = len(_CJK.findall(text))
    return wide + (len(text) - wide + 2) // 3


def _day() -> str:
    return f"{datetime.now(BEIJING):%Y-%m-%d}"


def record(model: dict[str, Any], what: tuple[str, str | None], usage: Any, sent: str, got: str, *, failed: bool = False) -> None:
    """记一笔。model 是 models.py 里的一条。记不下来不影响正在做的事。"""
    try:
        from ..db import col
        usage = usage if isinstance(usage, dict) else {}
        n_in, n_out = usage.get("prompt_tokens"), usage.get("completion_tokens")
        guessed = not (isinstance(n_in, int) and isinstance(n_out, int))
        if guessed:
            n_in, n_out = guess_tokens(sent), guess_tokens(got)
        price = model["price"]
        day, (purpose, pid) = _day(), what
        key = {"day": day, "purpose": purpose, "product_id": pid, "model": model["model"], "host": model["host"]}
        col("llm_usage").update_one({"_id": "|".join(str(v or "") for v in key.values())}, {
            "$setOnInsert": {**key, "month": day[:7]},
            "$inc": {"calls": 1, "failed": int(failed), "guessed": int(guessed), "input_tokens": n_in, "output_tokens": n_out,
                     "cost": 0.0 if price is None else n_in / 1e6 * price[0] + n_out / 1e6 * price[1],
                     "no_price": int(price is None and not model["local"])}}, upsert=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("模型用量没有记下来：%s", type(exc).__name__)


def spent(month: str | None = None) -> float:
    """这个月花了多少，元。"""
    from ..db import col
    return sum(d.get("cost") or 0 for d in col("llm_usage").find({"month": month or _day()[:7]}, {"cost": 1}))


def cap() -> float | None:
    from ..db import col
    return (col("settings").find_one({"_id": "llm"}) or {}).get("month_cap")


def blocked() -> str:
    """到了上限，说明为什么不能再调用；没到、没设上限时返回空串。

    调用前看一眼，不占名额：几件事同时在做时，会多出正在做的那几次。
    """
    try:
        limit = cap()
        if limit is None or (used := spent()) < limit:
            return ""
    except Exception:  # noqa: BLE001  # 库连不上时别的也做不了，不在这里拦
        return ""
    return f"这个月模型已经花了 {used:.2f} 元，到了上限 {limit:g} 元。下个月自动恢复，或者请管理员在「设置 › 公司和接口」里调高"


def summary(month: str | None = None) -> dict[str, Any]:
    """这个月花在哪里：按用途、品牌、模型各加一遍，花得多的在前。"""
    from ..db import col
    month = month or _day()[:7]
    rows = list(col("llm_usage").find({"month": month}))
    names = {p["product_id"]: p.get("name") for p in col("products").find({}, {"product_id": 1, "name": 1})}
    fields = ("calls", "failed", "guessed", "no_price", "input_tokens", "output_tokens", "cost")

    def add(label: Any) -> list[dict[str, Any]]:
        got: dict[str, dict[str, Any]] = {}
        for r in rows:
            one = got.setdefault(name := label(r), {"name": name, **dict.fromkeys(fields, 0)})
            for f in fields:
                one[f] += r.get(f) or 0
        return sorted(got.values(), key=lambda x: (-x["cost"], -x["calls"], x["name"]))
    return {"month": month, "months": sorted({*col("llm_usage").distinct("month"), _day()[:7]}, reverse=True), "cap": cap(), "blocked": blocked(),
            "total": {f: sum(r.get(f) or 0 for r in rows) for f in fields},
            "by_purpose": add(lambda r: PURPOSES.get(r["purpose"], (r["purpose"],))[0]),
            "by_product": add(lambda r: names.get(r["product_id"]) or "已删除的品牌" if r["product_id"] else "不分品牌"),
            "by_model": add(lambda r: r["model"]),
            "by_day": sorted(({"day": d["name"], "cost": d["cost"], "calls": d["calls"]} for d in add(lambda r: r["day"])), key=lambda d: d["day"])}
