"""采集机上跑的循环：问服务器有没有活，有就在自己的浏览器里问，把回答交回去。docs/31 §5.2。

不连数据库。出验证码、没有登录就停下叫人，不想办法绕过。
"""
from __future__ import annotations

import base64
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, ContextManager

import httpx

from . import doubao

IDLE_S = 10
ALIVE_EVERY_S = 30
SESSIONS: dict[str, Callable[[], ContextManager[Any]]] = {"doubao": doubao.open_session}
MAX_TEXT, MAX_URLS = 200_000, 300  # 和服务器收的上限一样
PAUSES = ("captcha", "rate_limited", "login")
Post = Callable[[str, dict[str, Any]], dict[str, Any]]


class Refused(RuntimeError):
    """服务器不认这台机器，再试也没用。"""


class Rejected(RuntimeError):
    """这一次的内容服务器不要，下一次照常。"""


def connect(server: str, token: str, ca: str | None = None) -> Post:
    """发请求。网络断了、服务器在重启，就一直等到恢复：问到的回答不能丢。"""
    if not server.startswith("https://") and not server.startswith(("http://127.0.0.1", "http://localhost")):
        raise Refused("服务器地址要用 https，不然钥匙会被别人看到")
    client = httpx.Client(base_url=server.rstrip("/") + "/api/machine/", headers={"Authorization": f"Bearer {token}"}, timeout=60, verify=ca or True)

    def post(path: str, body: dict[str, Any]) -> dict[str, Any]:
        wait = 5
        while True:
            try:
                r = client.post(path, json=body)
            except httpx.HTTPError as exc:
                print(f"[采集机] 连不上服务器（{type(exc).__name__}），{wait} 秒后再试", flush=True)
            else:
                if r.status_code < 400:
                    return r.json()
                if r.status_code in (401, 403):
                    raise Refused(f"服务器不认这把钥匙（{r.status_code}）")
                if r.status_code < 500 and r.status_code != 429:
                    raise Rejected(f"服务器没有接受（{r.status_code}）")  # 不打印返回内容，里面可能有问题原文
                print(f"[采集机] 服务器暂时有问题（{r.status_code}），{wait} 秒后再试", flush=True)
            time.sleep(wait)
            wait = min(60, wait * 2)
    return post


def _ask(ask: Any, task: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        ans = ask(task)
        if len(ans.text) > MAX_TEXT or len(ans.cited_urls) > MAX_URLS:  # 服务器不收，照没采到算
            raise RuntimeError("answer_too_long")
        shot = Path(ans.screenshot_path) if ans.screenshot_path else None
        out = {"text": ans.text, "cited_urls": ans.cited_urls, "captcha": ans.usage.get("captcha", 0),
               "shot": base64.b64encode(shot.read_bytes()).decode() if shot and shot.is_file() and shot.stat().st_size < 8_000_000 else None}
    except Exception as exc:  # noqa: BLE001  # 哪种错都要告诉服务器，由它决定停不停
        pause = getattr(exc, "pause", None)
        out = {"error": str(exc)[:200] or type(exc).__name__, "pause": pause if pause in PAUSES else None, "captcha": getattr(exc, "usage", {}).get("captcha", 0)}
    now = time.monotonic()
    return {**out, "task_id": task["task_id"], "latency_s": round(now - t0, 2), "sent_ago_s": round(now - task["sent_at"], 1) if "sent_at" in task else None}


def work(post: Post, *, sessions: dict[str, Any] | None = None, sleep: Callable[[float], None] = time.sleep, stop: Callable[[], bool] = lambda: False) -> None:
    """一直做下去。没活时关掉浏览器，登录状态留在这台电脑上。"""
    sessions = SESSIONS if sessions is None else sessions
    run = uuid.uuid4().hex[:8]
    opened: dict[str, tuple[ContextManager[Any], Any]] = {}

    def close() -> None:
        while opened:
            _, (cm, _ask_fn) = opened.popitem()
            try:
                cm.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001
                print(f"[采集机] 浏览器没有关好（{type(exc).__name__}）", flush=True)

    done = threading.Event()

    def beat() -> None:
        while not done.wait(ALIVE_EVERY_S):
            try:
                post("alive", {"run": run})
            except Refused:
                return
            except Rejected:
                continue
    threading.Thread(target=beat, daemon=True).start()

    def tell(path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return post(path, body)
        except Rejected as exc:
            print(f"[采集机] {exc}，接着做下一条", flush=True)
            return {"state": "idle"}
    try:
        while not stop():
            todo = tell("poll", {"run": run, "ready": list(opened)})
            state = todo["state"]
            if state == "idle":
                close()
                sleep(IDLE_S)
            elif state == "wait":
                sleep(min(60.0, todo["seconds"]))
            elif state == "open":
                platform = todo["platform"]
                print(f"[采集机] 打开浏览器：{platform}。如果要登录或者过验证码，请在窗口里操作", flush=True)
                cm = sessions[platform]()
                try:
                    opened[platform] = cm, cm.__enter__()
                except Exception as exc:  # noqa: BLE001
                    print(f"[采集机] 没有打开：{str(exc)[:200]}", flush=True)
                    tell("stuck", {"run": run, "job_id": todo["job_id"], "kind": "login", "detail": str(exc)[:200]})
            else:
                doubao._human_pause(1, 5)  # 间隔由服务器守着，这里再错开一点
                body = _ask(opened[todo["platform"]][1], todo["task"])
                took = tell("result", {"run": run, **body}).get("ok")
                print(f"[采集机] {'没采到：' + body['error'] if body.get('error') else '问好一条'}{'' if took else '（服务器没有收）'}", flush=True)
    finally:
        done.set()
        close()
