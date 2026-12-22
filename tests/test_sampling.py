"""抽检 sample_flag 稳定哈希抽样：确定性 + 约 10% 命中率。"""
from __future__ import annotations

from geo.scoring.r4 import _sample_flag


def test_deterministic() -> None:
    for sid in ("snap-1", "snap-2", "p-26624fae-q1", "abc123"):
        assert _sample_flag(sid) == _sample_flag(sid)
    # ObjectId 样式的非字符串 id 也稳定（str() 归一）
    class FakeOID:
        def __str__(self) -> str:
            return "6701f2a3b4c5d6e7f8090a0b"

    assert _sample_flag(FakeOID()) == _sample_flag("6701f2a3b4c5d6e7f8090a0b")


def test_ratio_near_ten_percent() -> None:
    hits = sum(_sample_flag(f"snap-{i}") for i in range(2000))
    assert 100 <= hits <= 300  # 期望 200±，宽松区间防哈希偏斜误报


def test_flag_true_ids_stable_across_types() -> None:
    true_ids = [f"snap-{i}" for i in range(500) if _sample_flag(f"snap-{i}")]
    assert true_ids  # 抽样非空
    assert all(_sample_flag(sid) for sid in true_ids)
