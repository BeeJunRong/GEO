"""投放登记脚本（M3）。用法：
python scripts/register_publish.py --draft-id d-xxxx --channel 官网 --url https://... --owner 某人
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.publish.records import register_publish  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft-id", required=True)
    ap.add_argument("--channel", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--owner", required=True)
    args = ap.parse_args()
    rec = register_publish(args.draft_id, args.channel, args.url, args.owner)
    print(f"登记成功 record_id={rec['record_id']} channel={rec['channel']}")


if __name__ == "__main__":
    main()