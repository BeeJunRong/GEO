"""问句集入库脚本。用法：python scripts/seed_questions.py [--dry-run]"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.questions.seed import seed_question_set  # noqa: E402


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    result = seed_question_set(dry_run=dry_run)
    print(f"问句集入库结果: {result}")
    if result["brand_word_ratio"] > 0.20:
        print("警告: 品牌词占比超过 20%，请检查问句集")


if __name__ == "__main__":
    main()