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
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

from ...diagnosis.fetch import fetch_image
from ...jobs.quota import BEIJING
from ...utils.jsonld import article_ld, hub_ld
from ...utils.product_match import product_name
from .. import web
from .base import AccountTrouble, Platform, Refused, Sent, Unclear, body_html, is_web, paragraphs, picture_file, placed, to_html


class Website(Platform):
    def problem(self, content: dict[str, Any], info: dict[str, Any]) -> str:
        if info["ai_used"] and info["ai_label"] == "platform":
            return "官网没有平台的声明功能，要选在正文里写明"
        return ""


def _html(content: dict[str, Any], info: dict[str, Any], task: dict[str, Any], upload: Callable[[str], str] | None = None) -> str:
    """正文，后面接人选好的相关阅读。专题的正文后面先接它收的文章。"""
    inside = "".join(f'<h2><a href="{html.escape(x["url"])}">{html.escape(x["title"], quote=False)}</a></h2>' + to_html([x["summary"]] if x["summary"] else [])
                     for x in content.get("items") or [])
    items = "".join(f'<li><a href="{html.escape(x["url"])}">{html.escape(x["title"], quote=False)}</a></li>' for x in task.get("links") or [])
    return body_html(content, info, upload) + inside + (f"<h2>相关阅读</h2><ul>{items}</ul>" if items else "")


def _json(body: Any) -> bytes:
    return json.dumps(body, ensure_ascii=False).encode()


# ---- WordPress ----

def _wp(account: dict[str, Any], keys: dict[str, str], method: str, path: str, body: Any = None, file: dict[str, str] | None = None) -> Any:
    """file：body 是文件的原始字节时，用这几个请求头。"""
    auth = "Basic " + base64.b64encode(f"{keys['username']}:{keys['app_password']}".encode()).decode()
    keys["authorization"] = auth  # 放进 keys，报错时一起遮住
    headers = {"Authorization": auth, **(file or ({"Content-Type": "application/json; charset=utf-8"} if body is not None else {}))}
    return web.send(method, f"{account['origin_url'].rstrip('/')}/wp-json/wp/v2/{path}", headers, body if file else _json(body) if body is not None else b"")


def _rows(found: Any) -> list[dict[str, Any]]:
    if not isinstance(found, list):
        raise Unclear("网站的回答看不懂。检查网站地址，以及 WordPress 的 REST 接口有没有打开")
    return [x for x in found if isinstance(x, dict)]


def _new(account: dict[str, Any], keys: dict[str, str], path: str, what: str, body: Any, file: dict[str, str] | None = None) -> dict[str, Any]:
    """在网站上新建一张图片或一个标签，返回网站给的那条。没有这一项权限的，文章记没收下，不停账号。"""
    try:
        made = _wp(account, keys, "POST", path, body, file)
    except Refused as exc:
        raise Refused(f"{what}没有成功：{exc}") from None
    except AccountTrouble as exc:
        if exc.code != 403:
            raise
        raise Refused(f"这个用户不能{what}，要「作者」以上。也可以去掉这一项再发") from None
    if not isinstance(made, dict) or not made.get("id"):
        raise Unclear(f"{what}以后网站的回答看不懂")
    return made


def _media(account: dict[str, Any], keys: dict[str, str], name: str, get: Callable[[], tuple[bytes, str]]) -> dict[str, Any]:
    """网站媒体库里叫这个名字的图，没有就取来传上去。所以重发时用的是传过的那张。"""
    for x in _rows(_wp(account, keys, "GET", "media?" + urlencode({"slug": name, "_fields": "id,slug,source_url"}))):
        if x.get("slug") == name:
            return x
    data, kind = get()
    return _new(account, keys, "media", "上传图片", data, {
        "Content-Type": kind, "Content-Disposition": f'attachment; filename="{name}.{kind.split("/")[1]}"'})


def _cover(account: dict[str, Any], keys: dict[str, str], url: str, slug: str) -> int:
    """封面图在网站媒体库里的编号。文件名由稿子和图片网址定下来。"""
    def get() -> tuple[bytes, str]:
        pic = fetch_image(url)
        if pic.error:
            raise Refused(f"封面图取不到：{pic.error}")
        return pic.html, pic.kind
    return _media(account, keys, f"{slug}-cover-{hashlib.sha256(url.encode()).hexdigest()[:8]}", get)["id"]


def _picture(account: dict[str, Any], keys: dict[str, str], picture_id: str) -> str:
    """一张配图在网站上的网址。图存好以后不会变，几篇文章共用一张。"""
    return str(_media(account, keys, f"geo-{picture_id}", lambda: picture_file(picture_id)).get("source_url") or "")


def _terms(account: dict[str, Any], keys: dict[str, str], kind: str, **search: str) -> dict[str, int]:
    """网站上的分类或标签：名字 -> 编号，最多 100 个。WordPress 给的名字是转义过的。"""
    rows = _rows(_wp(account, keys, "GET", f"{kind}?{urlencode({'per_page': 100, '_fields': 'id,name', **search})}"))
    return {html.unescape(str(x.get("name") or "")).strip(): x["id"] for x in rows if x.get("id")}


def _find(account: dict[str, Any], keys: dict[str, str], kind: str, name: str) -> int | None:
    """名字一样的那个，不分大小写。"""
    return next((n for x, n in _terms(account, keys, kind, search=name).items() if x.lower() == name.lower()), None)


def _extras(info: dict[str, Any], account: dict[str, Any], keys: dict[str, str], slug: str) -> dict[str, Any]:
    """封面、分类、标签在这个网站上的编号，没选的不带。标签没有就新建；分类是网站的栏目，没有就停下来问人。"""
    out: dict[str, Any] = {}
    for name in info.get("categories") or []:
        if not (n := _find(account, keys, "categories", name)):
            have = "、".join(list(_terms(account, keys, "categories"))[:20])
            raise Refused(f"网站上没有「{name}」这个分类，改成网站上有的，或者先在网站后台建好。现在有：{have}")
        out.setdefault("categories", []).append(n)
    if info["cover_url"]:
        out["featured_media"] = _cover(account, keys, info["cover_url"], slug)
    for name in info.get("tags") or []:
        out.setdefault("tags", []).append(_find(account, keys, "tags", name) or _new(account, keys, "tags", f"新建标签「{name}」", {"name": name})["id"])
    return out


def _slug(task: dict[str, Any]) -> str:
    """网址里的名字由稿子编号和版本定下来，重发时靠它认出已经发过。专题不带版本：每一版都是同一页。"""
    name = f"geo-{re.sub(r'[^a-z0-9]+', '-', task['draft_id'].lower()).strip('-')}"
    return name if "items" in task["content"] else f"{name}-v{task['rev']}"


_SEEN = {"_fields": "id,slug,link,status"}


def _on_site(account: dict[str, Any], keys: dict[str, str], tasks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """这几版里还在网站上的那一篇，前面的先算；都没有、或者在回收站里，返回 None。先按网址里的名字找，客户改过名字的按编号找。"""
    if not tasks:
        return None
    slugs = [_slug(t) for t in tasks]
    rows = _rows(_wp(account, keys, "GET", "posts?" + urlencode({"slug": ",".join(slugs), "status": "publish,draft,pending,private,future", **_SEEN})))
    by_slug = {p.get("slug"): p for p in rows if p.get("id")}
    for t, slug in zip(tasks, slugs):
        if slug in by_slug:
            return by_slug[slug]
        ref = str(t.get("platform_ref") or "")
        if not ref.isdigit():
            continue
        try:
            post = _wp(account, keys, "GET", f"posts/{ref}?" + urlencode({"context": "edit", **_SEEN}))
        except Refused:  # 没有这一篇了
            continue
        if isinstance(post, dict) and str(post.get("id")) == ref and post.get("status") != "trash":
            return post
    return None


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
        mine = _on_site(account, keys, [{**task, "platform_ref": ""}])
        if mine and "items" not in content:
            return _sent(mine)
        mine = mine or _on_site(account, keys, task.get("earlier") or [])  # 以前那一版还在，就改那一篇，网址不变
        return _sent(_wp(account, keys, "POST", f"posts/{mine['id']}" if mine else "posts", {
            "title": content["title"], **({} if mine else {"slug": slug}), "status": "publish", "excerpt": content["summary"],
            "content": _html(content, info, task, lambda i: _picture(account, keys, i)), **_extras(info, account, keys, slug)}))

    def withdraw(self, account, keys, task) -> None:
        """移进网站的回收站，客户后悔了还能在网站后台恢复。"""
        if not (post := _on_site(account, keys, [task])):
            return
        try:
            out = _wp(account, keys, "DELETE", f"posts/{post['id']}")
        except AccountTrouble as exc:
            if exc.code != 403:
                raise
            raise Refused("这个用户不能删除发过的文章，要「作者」以上") from None
        if not isinstance(out, dict) or out.get("status") != "trash":
            raise Unclear("网站的回答看不懂，先到网站上看这篇还在不在")

    def check(self, account, keys) -> str:
        me = _wp(account, keys, "GET", "users/me?context=edit")
        if not isinstance(me, dict) or not me.get("id"):
            raise Unclear("网站的回答看不懂。检查网站地址，以及 WordPress 的 REST 接口有没有打开")
        if not (me.get("capabilities") or {}).get("publish_posts"):
            raise Unclear("登录成功，但这个用户没有发布文章的权限，要「作者」以上")
        if not me["capabilities"].get("upload_files"):
            return "连通了，这个用户可以发布文章，但不能上传图片，带封面图或配图的发不出去"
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
        brand, day, items = product_name(task["product_id"]), datetime.now(BEIJING).date().isoformat(), content.get("items")
        more = {"items": [{k: x[k] for k in ("title", "url", "summary")} for x in items]} if items else {}
        if content.get("images"):  # 对方的网站取不到我们这里的图，所以把图一起发过去
            files = [(x, *picture_file(x["picture_id"])) for x in placed(content, info)]
            more["images"] = [{"after": x["after"], "alt": x["note"], "name": f"{x['picture_id']}.{kind.split('/')[1]}", "kind": kind,
                               "data": base64.b64encode(data).decode()} for x, data, kind in files]
        out = _hook(account, keys, task["task_id"], {"version": "1", "event": "topic.publish" if items else "article.publish", "article": {
            "id": task["draft_id"], "rev": task["rev"], "title": content["title"], "summary": content["summary"],
            "paragraphs": paragraphs(content, info), "html": _html(content, info, task),
            "links": [{"title": x["title"], "url": x["url"]} for x in task.get("links") or []],
            "cover_url": info["cover_url"], "categories": info.get("categories") or [], "tags": info.get("tags") or [],
            "jsonld": hub_ld(content, brand, day) if items else article_ld(content, brand, day), **more,
            "is_ad": info["is_ad"], "ai_used": info["ai_used"]}})
        out = out if isinstance(out, dict) else {}
        ref, url = str(out.get("id") or ""), out.get("url")
        if isinstance(url, str) and is_web(url):
            return Sent("published", ref, url)
        return Sent("in_review", ref)

    def withdraw(self, account, keys, task) -> None:
        out = _hook(account, keys, f"{task['task_id']}-withdraw", {
            "version": "1", "event": "topic.withdraw" if "items" in task["content"] else "article.withdraw",
            "article": {"id": task["draft_id"], "rev": task["rev"], "url": task.get("published_url") or ""}})
        if not isinstance(out, dict) or out.get("withdrawn") is not True:  # 没写这一步的网站也可能回 200
            raise Unclear("网站收到了，但没有说已经撤下。对方的接口要支持撤下，见接口说明")

    def check(self, account, keys) -> str:
        _hook(account, keys, f"check-{secrets.token_hex(8)}", {"version": "1", "event": "health.check"})
        return "连通了，网站收下了测试请求"


PLATFORMS = [
    WordPress("wordpress", "官网（WordPress）", way="direct", key_fields=("username", "app_password"), needs_origin=True, secure=True,
              can_check=True, takes_links=True, pictures=True, updates=True, origin_label="网站地址，例如 https://www.example.com",
              draft_todo="网站只存成了草稿或待审。到网站后台发布，再回来填网址"),
    Webhook("webhook", "官网（接收接口）", way="direct", key_fields=("secret",), needs_origin=True, secure=True,
            can_check=True, takes_links=True, pictures=True, updates=True, origin_label="网站接收文章的接口网址"),
]
