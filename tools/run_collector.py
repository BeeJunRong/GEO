"""采集机：在一台有浏览器的电脑上跑，替服务器去网页上问豆包。docs/31 §5.2。

    pip install httpx pymongo python-dotenv pyyaml playwright
    playwright install chromium
    python tools/run_collector.py --config collector.env

collector.env 里写两行，钥匙在「设置 › 公司和接口 › 采集机」登记时给：

    GEO_SERVER=https://你的地址
    GEO_MACHINE_TOKEN=geo-machine-…

证书是自己签的，再加一行 GEO_SERVER_CA=证书文件的位置。第一次会弹出浏览器，在里面登录豆包；登录状态留在这台电脑上，不会传走。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.collector import doubao, remote  # noqa: E402


def read(path: str | None) -> dict[str, str]:
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines() if path else []
    kept = dict(line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip().strip('"') for k, v in {**os.environ, **kept}.items() if k.strip().startswith("GEO_")}


def main() -> int:
    ap = argparse.ArgumentParser(description="采集机")
    ap.add_argument("--config", help="写着服务器地址和钥匙的文件")
    conf = read(ap.parse_args().config)
    if not conf.get("GEO_SERVER") or not conf.get("GEO_MACHINE_TOKEN"):
        print("没有填 GEO_SERVER 或 GEO_MACHINE_TOKEN，写法见这个文件开头")
        return 2
    doubao.OFFLINE = True
    if not doubao.has_browser():
        print("这台电脑上没有可用的浏览器，请先运行：playwright install chromium")
        return 2
    try:
        print("[采集机] 已启动，按 Ctrl+C 停止", flush=True)
        remote.work(remote.connect(conf["GEO_SERVER"], conf["GEO_MACHINE_TOKEN"], conf.get("GEO_SERVER_CA")))
    except remote.Refused as exc:
        print(f"[采集机] 停下了：{exc}。请检查地址和钥匙，或者看这台采集机是不是被停用了")
        return 1
    except KeyboardInterrupt:
        print("[采集机] 已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
