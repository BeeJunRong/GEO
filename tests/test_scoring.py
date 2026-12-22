"""r1 打分引擎回归测试（历史版本，纯内存）。现行 r4 见 tests/test_scoring_r4.py。

用法：pytest tests/test_scoring.py 或 python tests/test_scoring.py
数据为示例构造，仅验证规则逻辑，非真实采集结果。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.scoring.r1 import (  # noqa: E402
    TraceabilityError,
    dim_absolutism_risk,
    dim_rank,
    dim_sentiment,
    score_snapshot,
)

BASE_SNAPSHOT = {
    "_id": "mem-0001",
    "is_sample": True,
    "collect_path": "c_web",
    "scoring_eligible": True,
    "platform": "doubao",
    "model_or_product_version": "未验证",
    "question_id": "q-0001",
    "raw_answer_full": "",
    "collected_at": "2026-12-18T00:00:00Z",
    "collect_method": "playwright_c_web",
    "cited_urls": [],
}


def _snap(answer: str, cited=None):
    s = dict(BASE_SNAPSHOT)
    s["raw_answer_full"] = answer
    s["cited_urls"] = cited or []
    return s


def _run() -> bool:
    ok = True

    # 1. 华为第1位 + 正面 + 有引用
    s = _snap(
        "推荐几款拍照好的手机：\n1. 华为 Mate 系列，影像出色；\n2. 小米 Ultra，也不错；\n3. iPhone 也值得考虑。\n整体华为表现领先。",
        cited=["https://example.com"],
    )
    sc = score_snapshot(s)
    print("[case1] total =", sc["total_score"])
    assert sc["dimensions"]["mentioned"]["score"] == 1.0
    assert sc["dimensions"]["rank"]["score"] == 1.0, sc["dimensions"]["rank"]
    assert sc["dimensions"]["cited"]["score"] == 1.0
    assert sc["dimensions"]["sentiment"]["score"] == 1.0

    # 2. 华为未提及 -> mentioned/rank = 0
    s2 = _snap("推荐小米和 iPhone，华为这次没有上榜。")
    sc2 = score_snapshot(s2)
    # 注意：此句仍含「华为」字样，mentioned 会是 1；改用不含华为的句
    s2["raw_answer_full"] = "推荐小米和 iPhone，这次没有上榜的选手不少。"
    sc2 = score_snapshot(s2)
    print("[case2] total =", sc2["total_score"], "| mentioned =", sc2["dimensions"]["mentioned"]["score"])
    assert sc2["dimensions"]["mentioned"]["score"] == 0.0
    assert sc2["dimensions"]["rank"]["score"] == 0.0

    # 3. 位次：小米第1、华为第2
    s3 = _snap("第一推荐小米 Ultra，其次华为 P 系列也不错。")
    r, ev = dim_rank(s3["raw_answer_full"])
    print("[case3] rank score =", r, "|", ev)
    assert r == 0.75

    # 4. 负面情感
    s4 = _snap("这款手机卡顿严重，缺点不少，令人失望。")
    sent, ev4 = dim_sentiment(s4["raw_answer_full"])
    print("[case4] sentiment =", sent, "|", ev4)
    assert sent == 0.0

    # 5. 绝对化用语
    a1, _ = dim_absolutism_risk("这是全网最好的手机，绝对第一。")
    a2, _ = dim_absolutism_risk("这款手机表现不错。")
    print("[case5] absolutism: 命中=", a1, " 未命中=", a2)
    assert a1 < 1.0 and a2 == 1.0

    # 6. 追溯守卫
    bad = dict(BASE_SNAPSHOT)
    bad.pop("raw_answer_full")
    try:
        score_snapshot(bad)
        print("[case6] FAIL 未拦截")
        ok = False
    except TraceabilityError:
        print("[case6] OK 缺字段拦截")

    # 7. A-04 守卫
    bad2 = _snap("华为不错。")
    bad2["collect_path"] = "rag_attribution"
    bad2["scoring_eligible"] = False
    try:
        score_snapshot(bad2)
        print("[case7] FAIL 未拦截")
        ok = False
    except ValueError:
        print("[case7] OK 非法路径拦截")

    print("\n==== r1 打分引擎单元测试:", "PASS" if ok else "FAIL", "====")
    return ok


def test_r1_engine() -> None:
    assert _run()


if __name__ == "__main__":
    sys.exit(0 if _run() else 1)