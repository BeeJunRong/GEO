"""客户自己的官网：WordPress，或者网站自己写一个接收接口（docs/29 §11）。还没有在真网站上测过。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

from ...jobs.quota import BEIJING
from ...utils.jsonld import article_ld
from ...utils.product_match import product_name
from .. import web
from .base import Platform, Sent, Unclear, is_web, paragraphs, to_html


class Website(Platform):
    def problem(self, content: dict[str, Any], info: dict[str, Any]) -> str:
        if info["ai_used"] and info["ai_label"] == "platform":
            return "官网没有平台的声明功能，要选在正文里写明"
        return ""


def _html(content: dict[str, Any], info: dict[str, Any], task: dict[str, Any]) -> str:
    """正文，后面接人选好的相关阅读。"""
    items = "".join(f'<li><a href="{html.escape(x["url"])}">{html.escape(x["title"], quote=False)}</a></li>' for x in task.get("links") or [])
    return to_html(paragraphs(content, info)) + (f"<h2>相关阅读</h2><ul>{items}</ul>" if items else "")


def _json(body: Any) -> bytes:
    return json.dumps(body, ensure_ascii=False).encode()


# ---- WordPress ----

def _wp(account: dict[str, Any], keys: dict[str, str], method: str, path: str, body: Any = None) -> Any:
    auth = "Basic " + base64.b64encode(f"{keys['username']}:{keys['app_password']}".encode()).decode()
    keys["authorization"] = auth  # 放进 keys，报错时一起遮住
    headers = {"Authorization": auth, **({"Content-Type": "application/json; charset=utf-8"} if body is not None else {})}
    return web.send(method, f"{account['origin_url'].rstrip('/')}/wp-json/wp/v2/{path}", headers, _json(body) if body is not None else b"")


def _slug(task: dict[str, Any]) -> str:
    """网址里的名字由稿子编号和版本定下来，重发时靠它认出已经发过。"""
    return f"geo-{re.sub(r'[^a-z0-9]+', '-', task['draft_id'].lower()).strip('-')}-v{task['rev']}"


def _sent(post: Any) -> Sent:
    if not isinstance(post, dict) or not post.get("id"):
        raise Unclear("网站的回答看不懂，先到网站后台看有没有这篇")
    link = post.get("link")
    if post.get("status") == "publish" and isinstance(link, str) and is_web(link):
        return Sent("published", str(post["id"]), link)
    return Sent("draft_box", str(post["id"]))


@dataclass
class WordPress(Website):
    def send(self, content, info, account, keys, task) -> Sent:
        slug = _slug(task)
        found = _wp(account, keys, "GET", "posts?" + urlencode({"slug": slug, "status": "publish,draft,pending,private,future",
                                                                "_fields": "id,slug,link,status"}))
        if not isinstance(found, list):
            raise Unclear("网站的回答看不懂。检查网站地址，以及 WordPress 的 REST 接口有没有打开")
        if mine := next((p for p in found if isinstance(p, dict) and p.get("slug") == slug), None):
            return _sent(mine)
        return _sent(_wp(account, keys, "POST", "posts", {
            "title": content["title"], "slug": slug, "status": "publish", "excerpt": content["summary"],
            "content": _html(content, info, task)}))

    def check(self, account, keys) -> str:
        me = _wp(account, keys, "GET", "users/me?context=edit")
        if not isinstance(me, dict) or not me.get("id"):
            raise Unclear("网站的回答看不懂。检查网站地址，以及 WordPress 的 REST 接口有没有打开")
        if not (me.get("capabilities") or {}).get("publish_posts"):
            raise Unclear("登录成功，但这个用户没有发布文章的权限，要「作者」以上")
        return "连通了，这个用户可以发布文章"


# ---- 通用接收接口 ----

def _hook(account: dict[str, Any], keys: dict[str, str], key: str, body: dict[str, Any]) -> Any:
    """签名覆盖：方法、路径和参数、时间、随机数、幂等键、正文的 SHA-256。接收方照此验。"""
    url, data = account["origin_url"], _json(body)
    u = urlsplit(url)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    text = "\n".join(["POST", path, stamp, nonce, key, hashlib.sha256(data).hexdigest()])
    return web.send("POST", url, {
        "Content-Type": "application/json; charset=utf-8", "X-GEO-Timestamp": stamp, "X-GEO-Nonce": nonce,
        "X-GEO-Idempotency-Key": key, "X-GEO-Signature": hmac.new(keys["secret"].encode(), text.encode(), hashlib.sha256).hexdigest()}, data)


@dataclass
class Webhook(Website):
    def send(self, content, info, account, keys, task) -> Sent:
        out = _hook(account, keys, task["task_id"], {"version": "1", "event": "article.publish", "article": {
            "id": task["draft_id"], "rev": task["rev"], "title": content["title"], "summary": content["summary"],
            "paragraphs": paragraphs(content, info), "html": _html(content, info, task),
            "links": [{"title": x["title"], "url": x["url"]} for x in task.get("links") or []],
            "jsonld": article_ld(content, product_name(task["product_id"]), datetime.now(BEIJING).date().isoformat()),
            "is_ad": info["is_ad"], "ai_used": info["ai_used"]}})
        out = out if isinstance(out, dict) else {}
        ref, url = str(out.get("id") or ""), out.get("url")
        if isinstance(url, str) and is_web(url):
            return Sent("published", ref, url)
        return Sent("in_review", ref)

    def check(self, account, keys) -> str:
        _hook(account, keys, f"check-{secrets.token_hex(8)}", {"version": "1", "event": "health.check"})
        return "连通了，网站收下了测试请求"


PLATFORMS = [
    WordPress("wordpress", "官网（WordPress）", way="direct", key_fields=("username", "app_password"), needs_origin=True, secure=True,
              can_check=True, takes_links=True, origin_label="网站地址，例如 https://www.example.com",
              draft_todo="网站只存成了草稿或待审。到网站后台发布，再回来填网址"),
    Webhook("webhook", "官网（接收接口）", way="direct", key_fields=("secret",), needs_origin=True, secure=True,
            can_check=True, takes_links=True, origin_label="网站接收文章的接口网址"),
]
