"""官网部署脚本（M4）。用法：python scripts/deploy_draft.py --draft-id d-xxxx
真实目标站点待 M4-R1；当前为 DryRun 占位。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.deploy.site import deploy_draft  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft-id", required=True)
    args = ap.parse_args()
    rec = deploy_draft(args.draft_id)
    print(f"部署记录 record_id={rec['record_id']} channel={rec['channel']} url={rec['published_url']}")


if __name__ == "__main__":
    main()