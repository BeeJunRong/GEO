"""采集费用：价格和上限都来自环境变量，默认没有。没有价格就是「未知」，不猜。

价格：COLLECT_PRICE_<平台代号大写>=每百万输入 token 元,每百万输出 token 元,每千次搜索 元
上限：COLLECT_COST_CAP_ROUND（每轮，元）、COLLECT_COST_CAP_MONTH（每月，元）
"""
from __future__ import annotations

import math
import os
from typing import Any


class ConfigError(ValueError):
    """环境变量填错了。"""


def _number(name: str, text: str) -> float:
    try:
        v = float(text)
    except ValueError:
        v = math.nan
    if not (math.isfinite(v) and v >= 0):
        raise ConfigError(f"{name} 填写有误：「{text}」不是有效的金额")
    return v


def price(platform: str) -> tuple[float, float, float] | None:
    name = f"COLLECT_PRICE_{platform.upper()}"
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    parts = raw.split(",")
    if len(parts) != 3:
        raise ConfigError(f"{name} 填写有误：要三个数，用英文逗号隔开（输入价,输出价,每千次搜索价）")
    p_in, p_out, p_search = (_number(name, x) for x in parts)
    return p_in, p_out, p_search


def cost_of(platform: str, usage: dict[str, Any]) -> float | None:
    """一次提问的费用（元）。没有价格或没有用量时返回 None。"""
    p = price(platform)
    n_in, n_out = usage.get("input_tokens"), usage.get("output_tokens")
    if p is None or n_in is None or n_out is None:
        return None
    return n_in / 1e6 * p[0] + n_out / 1e6 * p[1] + (usage.get("search_count") or 0) / 1000 * p[2]


def _cap(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    return _number(name, raw) if raw else None


def round_cap() -> float | None:
    return _cap("COLLECT_COST_CAP_ROUND")


def month_cap() -> float | None:
    return _cap("COLLECT_COST_CAP_MONTH")
