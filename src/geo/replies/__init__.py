"""回复自己内容下面的评论（docs/30）。

没有到别人内容下面评论、点赞、收藏、全部发送、隐藏或删除评论的功能，不要加。
"""
from __future__ import annotations

from . import inbox, reader, sender


def work_once() -> bool:
    """执行进程用：读留言、分类配回复、自动发送各做一点，返回有没有做事。出错只打印类型，里面可能有评论原文。"""
    try:
        sender.expire()
        read = reader.read_due()
        sorted_out = inbox.sort_out()
        return sender.send_auto() or read or sorted_out
    except Exception as exc:  # noqa: BLE001
        print(f"[replies] 出错，稍后再看: {type(exc).__name__}")
        return False
