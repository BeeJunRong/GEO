"""纯标准库统计工具：Wilson 区间与两期比较，不依赖 Mongo或模型。"""
from __future__ import annotations

import math
from typing import Any


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """返回 k/n 的 95% Wilson 区间；n=0 时返回 None。"""
    if n <= 0:
        return None
    if k < 0 or k > n:
        raise ValueError(f"invalid binomial count: k={k}, n={n}")
    p = k / n
    mid = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    d = 1 + z * z / n
    return max(0.0, (mid - half) / d), min(1.0, (mid + half) / d)


def rate_summary(k: int, n: int) -> dict[str, Any]:
    ci = wilson(k, n)
    return {
        "k": k,
        "n": n,
        "rate": round(k / n, 4) if n else None,
        "ci": ci,
    }


def intervals_overlap(a: tuple[float, float] | None,
                      b: tuple[float, float] | None) -> bool | None:
    """None 表示样本不足，无法判断；端点相接也视为重叠。"""
    if a is None or b is None:
        return None
    return not (a[1] < b[0] or b[1] < a[0])


def comparison_status(base_ci: tuple[float, float] | None,
                      cur_ci: tuple[float, float] | None) -> dict[str, str]:
    overlap = intervals_overlap(base_ci, cur_ci)
    if overlap is None:
        return {"change_status": "insufficient_data", "change_label": "样本不足"}
    if overlap:
        return {"change_status": "not_detected", "change_label": "未检出变化"}
    return {"change_status": "significant", "change_label": "显著变化"}
