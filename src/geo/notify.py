"""该让人知道的事发到群里：哪些发、发到哪个群，在「设置 › 通知」里改。docs/31 §4.4。

出毛病的（alerts.KIND_LABELS 里那几种）一定发，不能关。这里的几种是平时的进展，可以关。
消息要经过群聊平台：只写平台、轮次和件数，不写客户名、问题和回答。发不出去不影响正在做的事。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from . import alerts
from .collector.platforms import platform_label
from .config import get_settings
from .db import col
from .utils.soft_delete import audit

log = logging.getLogger(__name__)

# 类别 -> (名称, 什么时候发, 默认发不发)
KINDS: dict[str, tuple[str, str, bool]] = {
    "round_done": ("一轮测完", "问完、打完分、报表出来的时候", True),
    "rate_drop": ("提到率变低", "同样的题，新的一轮比上一轮低，而且不是正常波动", True),
    "report_ready": ("报告等审核", "日报、周报、月报自动出好草稿的时候", True),
    "drafts_queued": ("定时写稿", "到点自动排了几篇新稿的时候", True),
    "lead_new": ("客户留言", "官网的留言表收到新留言的时候，不写是谁、留了什么", True),
    "task_due": ("任务到期", "每天早上一条：今天到期和已经过期的有几件", True),
}
HOSTS = {"qyapi.weixin.qq.com": "企业微信", "open.feishu.cn": "飞书", "open.larksuite.com": "飞书", "oapi.dingtalk.com": "钉钉"}


def _saved() -> dict[str, Any]:
    return col("settings").find_one({"_id": "notify"}) or {}


def view() -> dict[str, Any]:
    """给页面看的。地址里带密钥，只说是哪家的群、在哪里填的。"""
    saved, fixed = _saved(), get_settings().alert_webhook_url
    url = fixed or saved.get("webhook_url") or ""
    return {"group": HOSTS.get(urlsplit(url).hostname or "", "自定义地址") if url else None, "fixed": bool(fixed),
            "kinds": [{"key": k, "label": label, "when": when, "on": saved.get("on", {}).get(k, default)} for k, (label, when, default) in KINDS.items()],
            "always": list(alerts.KIND_LABELS.values())}


def save(url: str | None, on: dict[str, bool] | None, user: dict[str, Any]) -> dict[str, Any]:
    """url 为 None 不改，空串是不发了。"""
    new: dict[str, Any] = {}
    if url is not None:
        url = url.strip()
        if url and (urlsplit(url).scheme != "https" or urlsplit(url).hostname not in HOSTS):
            raise ValueError("要填企业微信、飞书或钉钉群机器人的地址，以 https:// 开头")
        new["webhook_url"] = url
    for k, v in (on or {}).items():
        if k not in KINDS:
            raise ValueError("没有这种通知")
        new[f"on.{k}"] = v
    if new:
        col("settings").update_one({"_id": "notify"}, {"$set": {**new, "updated_at": datetime.now(timezone.utc)}}, upsert=True)
        audit("notify_saved", actor=user, target="notify", detail={"group": "改了" if url else "清空了" if url == "" else "没改", "on": on or {}})
    return view()


def send(kind: str, title: str, detail: str = "") -> bool:
    try:
        if not _saved().get("on", {}).get(kind, KINDS[kind][2]):
            return False
        return alerts.send_alert(kind, title, detail)
    except Exception as exc:  # noqa: BLE001  # 通知出错不能连累正在做的事
        log.warning("通知没有发出去：%s", type(exc).__name__)
        return False


def after_round(job: dict[str, Any]) -> None:
    """一轮测完以后发。只和这家 AI 自己的前一轮比。真的变低了，先建一条专项诊断等负责人确认，不自动去查。"""
    name = f"{platform_label(job['platform'])}第 {job['collect_round']} 轮"
    send("round_done", f"{name}测完了", "到「分析 › 可见度」看结果")
    try:
        from .diagnosis.special import watch
        if not (found := watch(job)):
            return
        c, case = found["compare"], found["case"]
        detail = (f"和第 {c['base_round']} 轮比，共同题 {c['common_questions']} 道，提到的回答从 {c['base']['k']}/{c['base']['n']} 降到 {c['cur']['k']}/{c['cur']['n']}。{found['why']}。"
                  + ("请负责人到「优化 › 选题 › 查没被引用的原因」确认要不要查" if case else "到「分析 › 可见度」看是哪些问题"))
        send("rate_drop", f"{name}的提到率比上一轮低" + (f"（{case['special_id']}）" if case else ""), detail)
    except Exception as exc:  # noqa: BLE001
        log.warning("测完以后的检查没有做成：%s", type(exc).__name__)
