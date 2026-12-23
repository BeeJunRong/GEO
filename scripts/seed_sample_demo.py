"""插入示例数据（is_sample=true）用于演示报表渲染。非真实采集结果。

用法：python scripts/seed_sample_demo.py
注意：示例数据带 is_sample=true，真实报表默认排除（include_sample=False）。
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import col  # noqa: E402
from geo.scoring.engine import score_snapshot  # noqa: E402

SAMPLE_ANSWER = (
    "推荐几款拍照好的手机：\n1. 华为 Mate 系列，影像出色；\n"
    "2. 小米 Ultra，也不错；\n3. iPhone 也值得考虑。\n整体华为表现领先。"
)


def main() -> None:
    snaps = col("eval_snapshots")
    scores = col("scores")
    snap = {
        "is_sample": True,  # 示例数据标记
        "collect_path": "c_web",
        "scoring_eligible": True,
        "platform": "doubao",
        "model_or_product_version": "未验证",
        "question_id": "q-0001",
        "question_set_version": "formal",
        "raw_answer_full": SAMPLE_ANSWER,
        "collected_at": datetime.now(timezone.utc),
        "collect_method": "playwright_c_web",
        "mentions_brand": True,
        "brand_rank": 1,
        "sentiment": "positive",
        "cited_urls": ["https://example.com"],
        "screenshot_path": None,
        "collect_round": 1,
        "product_id": "p-huawei-phone",
    }
    res = snaps.update_one(
        {"question_id": "q-0001", "platform": "doubao", "collect_round": 1, "is_sample": True},
        {"$set": snap},
        upsert=True,
    )
    snap_id = res.upserted_id or snaps.find_one({"question_id": "q-0001", "is_sample": True})["_id"]
    snap_with_id = {**snap, "_id": snap_id}
    sc, _, _ = score_snapshot(snap_with_id, "华为", llm_enabled=False)
    scores.update_one({"snapshot_id": snap_id, "rule_version": sc["rule_version"]}, {"$set": sc}, upsert=True)
    print(f"示例数据已插入（is_sample=true）: snapshot_id={snap_id}, total_score={sc['total_score']}")
    print("提示：此为示例数据，非真实采集结果；真实报表默认排除。")


if __name__ == "__main__":
    main()