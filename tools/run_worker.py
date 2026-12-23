"""采集执行进程。网页上确认的采集任务都由它来跑；没有它在运行，任务会一直排队。

    python tools/run_worker.py

可以同时开几个：网页平台同时只会有一个进程在用浏览器，其他进程去做 API 的任务。
"""
from __future__ import annotations

import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.config import get_settings  # noqa: E402
from geo.jobs.worker import run_forever  # noqa: E402


def main() -> None:
    get_settings()  # 读入 .env 里的密钥和价格
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # 停容器时先关好浏览器，保住登录状态
    try:
        run_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
