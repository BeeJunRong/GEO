"""打分脚本：没打过分的、回答更新过的、品牌配置或引用的事实改过的、上次有没测到的，重新打分。和流水线用同一套判断。

用法：python scripts/run_score.py --product 产品编号 [--version formal] [--platform doubao]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.pipeline.run import ModelDown, _score_step  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=None, help="不填就是全部题库")
    ap.add_argument("--platform", default="doubao")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    args = ap.parse_args()
    try:
        r = _score_step(args.version, args.platform, args.product)
    except ModelDown as exc:
        sys.exit(f"{exc}。打好的分都留着，模型恢复后再运行一次")
    print(f"打分完成：重新打分 {r['scored']}，追溯作废 {r['trace_invalid']}，路径拒算 {r['path_rejected']}")


if __name__ == "__main__":
    main()
