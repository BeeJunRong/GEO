"""M1 本地冒烟验证：seed + 规则打分 + 追溯/A-04 守卫。不依赖豆包登录。

用法：python scripts/verify_m1.py
注意：第 2 步使用「示例数据，非真实采集结果」，仅在内存验证打分逻辑，不写入真实库。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import ping  # noqa: E402
from geo.questions.seed import seed_question_set  # noqa: E402
from geo.scoring.engine import TraceabilityError, score_snapshot  # noqa: E402


def main() -> None:
    ok = True

    print("== 0. MongoDB 连通 ==")
    p = ping()
    print("ping:", p)
    ok = ok and p

    print("\n== 1. 问句集 v1 入库（幂等）==")
    r = seed_question_set()
    print(r)
    ok = ok and r["total"] == 30 and r["brand_word_ratio"] <= 0.20

    print("\n== 2. 规则打分（示例数据，非真实采集结果）==")
    sample = {
        "_id": "sample-0001",
        "is_sample": True,
        "collect_path": "c_web",
        "scoring_eligible": True,
        "platform": "doubao",
        "model_or_product_version": "未验证",
        "question_id": "q-0001",
        "raw_answer_full": (
            "推荐几款拍照好的手机：\n1. 华为 Mate 系列，影像出色；\n"
            "2. 小米 Ultra，也不错；\n3. iPhone 也值得考虑。\n整体华为表现领先。"
        ),
        "collected_at": "2026-12-18T00:00:00Z",
        "collect_method": "playwright_c_web",
        "cited_urls": ["https://example.com"],
    }
    doc, acc_pending, writeback = score_snapshot(sample, "华为手机", llm_enabled=False)
    print("total_score:", doc["total_score"], "| acc_pending:", len(acc_pending), "| writeback:", writeback)
    for k, v in doc["dimensions"].items():
        print(f"  {k}: score={v['score']} weight={v['weight']} | {v['evidence']}")

    print("\n== 3. 追溯守卫：缺必填字段应作废 ==")
    bad = dict(sample)
    bad.pop("raw_answer_full")
    try:
        score_snapshot(bad, "华为手机", llm_enabled=False)
        print("FAIL: 未拦截缺字段快照")
        ok = False
    except TraceabilityError as e:
        print("OK 拦截:", e)

    print("\n== 4. A-04 守卫：非 c_web / scoring_eligible=false 禁算 ==")
    bad2 = dict(sample)
    bad2["collect_path"] = "rag_attribution"
    bad2["scoring_eligible"] = False
    try:
        score_snapshot(bad2, "华为手机", llm_enabled=False)
        print("FAIL: 未拦截非法路径")
        ok = False
    except ValueError as e:
        print("OK 拦截:", e)

    print("\n==== 冒烟验证结果:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()