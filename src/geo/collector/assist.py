"""采集辅助虚拟屏（noVNC）：Xvfb :99 + openbox + x11vnc + websockify :6080。

服务器无 DISPLAY 且需有头采集（人工登录/拖滑块）时自动拉起（幂等、脱离进程存活）；
用户经端口转发 6080 打开 http://localhost:6080/vnc.html 直接观看与操作。
openbox 一并拉起（窗口焦点/交互更正常）。GEO_NO_ASSIST=1 则不拉起（无 DISPLAY 回退 headless）。

注意：noVNC 键盘在本环境（Xvfb+Chromium）始终无效——XTEST 注入的按键被 Chromium 丢弃
（有无 WM 均实测如此），故提供「远程输入」队列：Web 端按键入队，采集在登录/校验等待
循环里 pump() 送进页面（Playwright CDP 路径，不经 X）。鼠标（点登录按钮/拖滑块）经 noVNC 可用。
"""
from __future__ import annotations

import os
import queue
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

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


def _wm_up(disp: str = DISPLAY) -> bool:
    try:
        from Xlib import display as xdisp
    except ImportError:
        return subprocess.run(["pgrep", "-x", "openbox"], stdout=subprocess.DEVNULL).returncode == 0
    try:
        d = xdisp.Display(disp)
        atom = d.intern_atom("_NET_SUPPORTING_WM_CHECK")
        ok = d.screen().root.get_full_property(atom, 0) is not None
        d.close()
        return ok
    except Exception:  # noqa: BLE001
        return False


def _spawn(cmd: list[str], env: dict[str, str] | None = None) -> None:
    with open(LOG, "ab") as log:
        subprocess.Popen(cmd, stdout=log, stderr=log, start_new_session=True,
                         env={**os.environ, **(env or {})})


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
    if shutil.which("openbox") and not _wm_up():
        _spawn(["openbox"], env={"DISPLAY": DISPLAY})
        for _ in range(10):
            if _wm_up():
                break
            time.sleep(0.25)
    if shutil.which("x11vnc") and not _port_open(VNC_PORT):
        _spawn(["x11vnc", "-display", DISPLAY, "-forever", "-shared",
                "-localhost", "-rfbport", str(VNC_PORT)])
    if shutil.which("websockify") and not _port_open(NOVNC_PORT):
        _spawn(["websockify", f"127.0.0.1:{NOVNC_PORT}", f"localhost:{VNC_PORT}"])
    os.environ["DISPLAY"] = DISPLAY
    print(f"[assist] 虚拟屏 {DISPLAY}；noVNC 观看: http://localhost:{NOVNC_PORT}/vnc.html（需端口转发 {NOVNC_PORT}）")
    return DISPLAY


# ---- 远程输入桥（noVNC 键盘不可用的替代）：Web 入队 → 采集等待循环 pump 到页面 ----
_KEYQ: "queue.Queue[tuple[str, str]]" = queue.Queue()


def push_text(text: str) -> None:
    _KEYQ.put(("text", text))


def push_key(key: str) -> None:
    _KEYQ.put(("key", key))


def pump(page: Any) -> int:
    """把队列中的远程输入发到页面当前焦点控件（Playwright CDP，不经 X）。返回发送条数。"""
    n = 0
    while True:
        try:
            kind, val = _KEYQ.get_nowait()
        except queue.Empty:
            return n
        try:
            if kind == "text":
                page.keyboard.type(val, delay=25)
            else:
                page.keyboard.press(val)
            n += 1
        except Exception as exc:  # noqa: BLE001
            print(f"[assist] 远程输入发送失败: {exc}")
