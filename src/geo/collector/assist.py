"""采集辅助虚拟屏（noVNC）：Xvfb :99 + x11vnc + websockify :6080。

服务器无 DISPLAY 且需有头采集（人工登录/拖滑块）时自动拉起（幂等、脱离进程存活）；
用户经端口转发 6080 打开 http://localhost:6080/vnc.html 直接观看与操作。
GEO_NO_ASSIST=1 则不拉起（此时无 DISPLAY 会回退 headless 由调用方决定）。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

DISPLAY = ":99"
VNC_PORT = 5900
NOVNC_PORT = 6080
LOG = Path(__file__).resolve().parents[3] / "artifacts" / "assist.log"


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def _xvfb_up() -> bool:
    try:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(0.3)
        s.connect("/tmp/.X11-unix/X99")
        s.close()
        return True
    except OSError:
        return False


def _spawn(cmd: list[str]) -> None:
    with open(LOG, "ab") as log:
        subprocess.Popen(cmd, stdout=log, stderr=log, start_new_session=True)


def ensure_assist() -> str | None:
    """确保有可用虚拟屏；返回 DISPLAY 值（失败返回 None）。"""
    if os.environ.get("GEO_NO_ASSIST") == "1":
        return None
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    if not shutil.which("Xvfb"):
        return None
    if not _xvfb_up():
        _spawn(["Xvfb", DISPLAY, "-screen", "0", "1280x800x24"])
        for _ in range(20):
            if _xvfb_up():
                break
            time.sleep(0.25)
        else:
            return None
    if shutil.which("x11vnc") and not _port_open(VNC_PORT):
        _spawn(["x11vnc", "-display", DISPLAY, "-forever", "-shared",
                "-localhost", "-rfbport", str(VNC_PORT)])
    if shutil.which("websockify") and not _port_open(NOVNC_PORT):
        _spawn(["websockify", f"127.0.0.1:{NOVNC_PORT}", f"localhost:{VNC_PORT}"])
    os.environ["DISPLAY"] = DISPLAY
    print(f"[assist] 虚拟屏 {DISPLAY}；noVNC 观看: http://localhost:{NOVNC_PORT}/vnc.html（需端口转发 {NOVNC_PORT}）")
    return DISPLAY
