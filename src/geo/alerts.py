"""告警入口：服务不通、备份失败、采集失败、发布出问题、评论要马上处理，都从这里发出去。

任何情况下都不抛错：告警发不出去，不能连累正在做的事。没有配置 webhook 时返回 False。
只用标准库：服务起不来的时候，运维脚本要能直接用机器上的 Python 发（python3 -m geo.alerts 类别 标题 [详情]）。
消息会经过群聊平台，标题和详情里不要写客户名、问题和回答。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .config import get_settings

log = logging.getLogger(__name__)

WINDOW_S = 30 * 60
KIND_LABELS = {"service_down": "服务不通", "backup_failed": "备份失败", "report_failed": "定时出报告失败", "write_failed": "定时写稿失败", "collect_failed": "采集失败",
               "publish_failed": "发布出问题", "comment_urgent": "评论要处理", "model_switched": "换了备用模型", "model_cap": "模型花费到上限"}


def build_payload(url: str, text: str) -> dict:
    """飞书一种格式；企业微信和钉钉格式相同。"""
    if (urlsplit(url).hostname or "").endswith(("feishu.cn", "larksuite.com")):
        return {"msg_type": "text", "content": {"text": text}}
    return {"msgtype": "text", "text": {"content": text}}


def _claim(mark: Path) -> bool:
    """30 分钟内没发过才返回 True。用文件记，后端、采集进程和运维脚本才能共用。"""
    try:
        mark.parent.mkdir(parents=True, exist_ok=True)
        if mark.exists() and time.time() - mark.stat().st_mtime >= WINDOW_S:
            mark.unlink(missing_ok=True)
        mark.touch(exist_ok=False)
    except OSError:  # 已经有标记就不发；目录用不了、记不下来时，宁可重复发也不能不发
        return not mark.exists()
    return True


def _post(url: str, text: str) -> None:
    req = urllib.request.Request(url, data=json.dumps(build_payload(url, text)).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        reply = json.load(r)
    # 三家都是 HTTP 200 加返回码，0 才算成功：企业微信、钉钉叫 errcode，飞书叫 code
    if reply.get("errcode", reply.get("code")) != 0:
        raise RuntimeError("平台没有接收")


# 平时的进展，不是出了毛病。哪些发由 notify.py 管
NEWS_LABELS = {"round_done": "一轮测完", "rate_drop": "提到率变低", "report_ready": "报告等审核", "drafts_queued": "定时写稿", "task_due": "任务到期", "lead_new": "客户留言"}


def webhook_url() -> str:
    """服务器 .env 里填了的优先，没填用「设置 › 通知」里填的。运维脚本直接运行时读不了库，只用 .env。"""
    if url := get_settings().alert_webhook_url:
        return url
    try:
        from .db import col
        return (col("settings").find_one({"_id": "notify"}) or {}).get("webhook_url") or ""
    except Exception:  # noqa: BLE001  # 没装数据库驱动，或者库连不上
        return ""


def _text(kind: str, title: str, detail: str) -> str:
    # 钉钉机器人的关键词填 GEO 就能通过它的安全检查
    head = f"【GEO 通知】{NEWS_LABELS[kind]}" if kind in NEWS_LABELS else f"【GEO 告警】{KIND_LABELS.get(kind, kind)}"
    return "\n".join(x for x in (head, title, detail[:500], f"{datetime.now(timezone(timedelta(hours=8))):%Y-%m-%d %H:%M}") if x)


def send_test() -> bool:
    """「设置 › 通知」里的「发一条试试」，不受 30 分钟只发一次的限制。"""
    try:
        if not (url := webhook_url()):
            return False
        _post(url, _text("测试", "这是一条测试消息", "收到就说明通知能用"))
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("测试消息没有发出去：%s", type(e).__name__)
        return False


def send_alert(kind: str, title: str, detail: str = "") -> bool:
    """kind ∈ service_down | backup_failed | collect_failed | publish_failed | comment_urgent。发送成功返回 True。

    类别和标题都相同算同一件事，30 分钟内只发一次。会变的内容（时间、次数）写在 detail 里。
    """
    try:
        s = get_settings()
        if not (url := webhook_url()):
            return False
        mark = Path(s.alert_state_dir) / hashlib.sha256(f"{kind}\n{title}".encode()).hexdigest()[:32]
        if not _claim(mark):
            return False
        try:
            _post(url, _text(kind, title, detail))
        except Exception:
            mark.unlink(missing_ok=True)  # 没发出去，不能挡住下一次
            raise
        return True
    except Exception as e:  # noqa: BLE001
        # 只记错误类型：错误内容里可能有带密钥的地址
        log.warning("告警没有发出去：%s", type(e).__name__)
        return False


if __name__ == "__main__":
    sys.exit(0 if send_alert(*sys.argv[1:4]) else 1)
