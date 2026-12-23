"""通道分开：平台代号决定通道；API 和网页的回答都能打分，但不会混在一起统计。"""
import pytest

from geo.collector.platforms import API, PLATFORMS, WEB, channel_of, platform_label
from geo.scoring.r4 import score_snapshot
from datetime import datetime, timezone


def _snap(path):
    return {"_id": "s", "collect_path": path, "scoring_eligible": True, "platform": "x",
            "raw_answer_full": "推荐甲品牌", "collected_at": datetime.now(timezone.utc),
            "model_or_product_version": "未知", "collect_method": "m"}


def test_every_platform_has_one_channel():
    assert channel_of("doubao") == WEB
    assert {channel_of(p) for p in PLATFORMS if p.endswith("_api")} == {API}
    with pytest.raises(ValueError):
        channel_of("nope")
    assert platform_label("qwen_api") == "通义千问（官方 API）"


@pytest.mark.parametrize("path", [WEB, API])
def test_both_channels_can_be_scored(path):
    doc, _, _ = score_snapshot(_snap(path), "甲品牌", llm_enabled=False)
    assert doc["dimensions"]["mention"]["score"] == 1.0


@pytest.mark.parametrize("path", [None, "", "rag_attribution", "desktop"])
def test_unknown_channel_is_rejected(path):
    with pytest.raises(ValueError):
        score_snapshot(_snap(path), "甲品牌", llm_enabled=False)
