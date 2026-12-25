"""百家号的官方发文接口。字段和错误码见 docs/29 第 6、7 节，还没有在真平台上测过。

没有查文章状态的接口，所以收下以后只记「平台审核中」，由人确认。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .base import Platform, Sent, Unclear, paragraphs, post, raise_for, to_html

HOST = "https://baijiahao.baidu.com"  # 文档写的是 http，密钥会明文传，所以用 https
_STOP = {60000005: "账号没有审核通过，或者被禁言", 60000009: "账号不存在", 60001001: "授权没有通过，密钥可能不对或换过",
         60001008: "今天的发文篇数超了", 60001009: "今天的发文篇数用完了"}
_REFUSE = (2, 60001003)
TITLE_MIN = 8


@dataclass
class Baijiahao(Platform):
    def problem(self, content: dict[str, Any], info: dict[str, Any]) -> str:
        n = len(content["title"])
        if not TITLE_MIN <= n <= self.title_max:
            return f"标题 {n} 字，百家号要 {TITLE_MIN} 到 {self.title_max} 字"
        if len(to_html(paragraphs(content, info))) > self.body_max:
            return f"正文太长，百家号最多 {self.body_max} 字"
        if info["ai_used"] and info["ai_label"] == "platform":
            return "百家号的接口没有声明 AI 的选项，要选在正文里写明"
        return ""

    def send(self, content: dict[str, Any], info: dict[str, Any], account: dict[str, Any], keys: dict[str, str],
             task: dict[str, Any]) -> Sent:
        body = {"app_id": keys["app_id"], "app_token": keys["app_token"], "title": content["title"],
                "content": to_html(paragraphs(content, info)), "origin_url": account["origin_url"], "is_original": 0}
        if info["cover_url"]:
            body["cover_images"] = json.dumps([{"src": info["cover_url"]}])  # 文档要求是一段 JSON 文字
        r = post(f"{HOST}/builderinner/open/resource/article/publish", body)
        if type(r.get("errno")) is not int:
            raise Unclear("平台的回答里没有错误码")
        if r["errno"]:
            raise_for(r["errno"], r.get("errmsg"), _STOP, _REFUSE)
        ref = r["data"].get("article_id") if isinstance(r.get("data"), dict) else None
        if not ref:
            raise Unclear("平台说成功了，但是没有给文章编号")
        return Sent("in_review" if info["cover_url"] else "draft_box", str(ref))


PLATFORMS = [Baijiahao("baijiahao", "百家号", way="direct", key_fields=("app_id", "app_token"), needs_origin=True,
                       title_max=40, body_max=20000,
                       draft_todo="没有封面图，文章在百家号的草稿箱里。到后台补上封面，点发布，再回来填网址")]
