"""官网部署脚本（M4）。用法：python scripts/deploy_draft.py --draft-id d-xxxx
真实目标站点待 M4-R1；现在只检查审核，什么都不发。"""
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
    print(f"审核检查通过，draft_id={rec['draft_id']} 第 {rec['rev']} 版。还没有接官网，什么都没发出去")


if __name__ == "__main__":
    main()