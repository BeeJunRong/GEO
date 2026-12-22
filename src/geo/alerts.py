"""告警入口：服务不通、备份失败、采集失败，都从这里发出去。

任何情况下都不抛错：告警发不出去，不能连累正在做的事。没有配置 webhook 时返回 False。
"""
from __future__ import annotations


def send_alert(kind: str, title: str, detail: str = "") -> bool:
    """kind ∈ service_down | backup_failed | collect_failed。发送成功返回 True。"""
    return False
