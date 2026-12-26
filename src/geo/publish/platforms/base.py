"""各平台共用的一层：一个平台要说明自己怎么发、有什么限制，能用接口发的再写 send。

发出去的结果只有四种：收下了（Sent）、明确没收（Refused）、账号有问题（AccountTrouble）、说不清（Unclear）。
拿不准的一律算说不清，由人到平台看过再定，不能重发。
"""
from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from ...db import col

TIMEOUT_S = 30.0
AI_LINE = "本文由 AI 辅助生成，经人工审核。"
AD_LINE = "广告"
CELL = "border:1px solid #ccc;padding:6px 10px;text-align:left"  # 发出去的表格每一格的样式
_BAR = re.compile(r"(?<!\\)\|")

# httpx 会把整个网址写进日志，公众号的凭据就在网址里
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


class Refused(Exception):
    """平台明确没有收下这篇。"""


class AccountTrouble(Exception):
    """限流、权限、账号异常：平台没有收下，账号也要停。code：对方返回的状态码，不知道的是 0。"""

    def __init__(self, reason: str, code: int = 0):
        super().__init__(reason)
        self.code = code


class Unclear(Exception):
    """不知道平台收没收。"""


class Again(Exception):
    """可以过一会儿再发一次，不会发重。只有对方能认出重复的平台能用。maybe：对方有没有可能已经收到。"""

    def __init__(self, reason: str, maybe: bool):
        super().__init__(reason)
        self.maybe = maybe


@dataclass
class Sent:
    status: str  # draft_box | in_review | published。接口收下不等于已发布
    ref: str     # 平台给的编号
    url: str = ""  # 读者能打开的网址，只有 published 有


@dataclass
class Platform:
    key: str
    label: str
    way: str = "manual"               # direct 接口发文 | draft_box 写进草稿箱 | manual 备稿
    key_fields: tuple[str, ...] = ()  # 密钥文件里要有哪几项
    needs_origin: bool = False        # 账号上要不要填网址
    origin_label: str = "原文网址（百家号要求每篇都写，一般填品牌官网）"
    secure: bool = False              # 网址必须是 https，因为密钥会发过去
    can_check: bool = False           # 能不能发一个测试请求
    takes_links: bool = False         # 是自己的官网：正文后面能附「相关阅读」，能带分类和标签
    pictures: bool = False            # 正文配图带不带得过去
    updates: bool = False             # 改过再发，更新的是网站上原来那一篇；也能从这里撤下
    title_max: int | None = None
    body_max: int | None = None
    limit_note: str = ""              # 字数是从哪里看来的
    draft_todo: str = ""              # 进了草稿箱以后，人要做什么
    editor_url: str = ""              # 备稿平台：在哪一页写文章，浏览器助手用
    hosts: tuple[str, ...] = ()       # 备稿平台的域名，助手只在这些网站上填
    reply_api: bool = False           # 有没有官方的留言接口，见 docs/30

    def problem(self, content: dict[str, Any], info: dict[str, Any]) -> str:
        """这篇为什么不能发到这个平台；可以发时返回空串。"""
        return ""

    def missing(self, info: dict[str, Any]) -> str:
        """还差什么才能发，补上就接着发。"""
        return ""

    def not_article(self, url: str) -> str:
        """助手交回来的为什么不像读者能打开的文章；像的时候返回空串。"""
        host = (urlsplit(url).hostname or "") if is_web(url) else ""
        if not any(host == h or host.endswith(f".{h}") for h in self.hosts):
            return f"这不是{self.label}的网址，先打开发出去的那篇文章"
        parts = [x for x in urlsplit(url).path.split("/") if x]
        if not parts or host.startswith(("mp.", "creator.")) or {"edit", "write"} & set(parts):
            return "这是首页、后台或者写文章的页面，不是文章。先打开发出去的那篇文章"
        return ""

    def send(self, content: dict[str, Any], info: dict[str, Any], account: dict[str, Any], keys: dict[str, str],
             task: dict[str, Any]) -> Sent:
        """发一篇。中途拿到的凭据也放进 keys，报错时才能一起遮住。"""
        raise NotImplementedError

    def withdraw(self, account: dict[str, Any], keys: dict[str, str], task: dict[str, Any]) -> None:
        """撤下发过的一篇，已经没有了也算成。没撤成的抛错。updates 的平台才要写。"""
        raise NotImplementedError

    def check(self, account: dict[str, Any], keys: dict[str, str]) -> str:
        """试一下账号和密钥通不通，返回给人看的话。can_check 的平台才要写。"""
        raise NotImplementedError


def is_web(url: str) -> bool:
    """读者能打开的网址。占位的 dryrun://、带账号密码的都不算。"""
    try:
        u = urlsplit(url)
        return u.scheme in ("http", "https") and bool(u.hostname) and "@" not in u.netloc
    except ValueError:
        return False


def paragraphs(content: dict[str, Any], info: dict[str, Any]) -> list[str]:
    """正文，加上人选的广告和 AI 标识。审过的文字一个字不动。"""
    label = info["ai_used"] and info["ai_label"] in ("text", "both")
    return [*([AD_LINE] if info["is_ad"] else []), *content["body_paragraphs"], *([AI_LINE] if label else [])]


def table_rows(paragraph: str) -> list[list[str]] | None:
    """整段是一张 Markdown 表格的，拆成格子，第一行是表头；不是就返回 None。格子里的竖线写成 \\|。"""
    lines = [x.strip() for x in paragraph.split("\n") if x.strip()]
    if len(lines) < 2 or not all(x.startswith("|") for x in lines):
        return None
    return [[c.strip().replace("\\|", "|") for c in _BAR.split(re.sub(r"(?<!\\)\|$", "", x[1:]))]
            for x in lines if not re.fullmatch(r"[|\s:-]+", x)] or None


def _table_html(rows: list[list[str]]) -> str:
    """边框写在每一格上：公众号会去掉样式表。短的行补空格子。"""
    wide = max(map(len, rows))
    line = lambda row, tag: "<tr>" + "".join(  # noqa: E731
        f'<{tag} style="{CELL}">{html.escape(c, quote=False)}</{tag}>' for c in [*row, *[""] * (wide - len(row))]) + "</tr>"
    return (f'<table style="border-collapse:collapse"><thead>{line(rows[0], "th")}</thead>'
            f'<tbody>{"".join(line(r, "td") for r in rows[1:])}</tbody></table>')


def to_html(parts: list[str]) -> str:
    """一段一个 <p>，段里的换行照留；整段是表格的画成表格。字一个不动。"""
    return "".join(_table_html(rows) if (rows := table_rows(p)) else "<p>" + html.escape(p, quote=False).replace("\n", "<br>") + "</p>"
                   for p in parts)


def placed(content: dict[str, Any], info: dict[str, Any]) -> list[dict[str, Any]]:
    """正文配图，after 换成在 paragraphs() 里是第几段：前面加了「广告」的要往后挪一段。"""
    return [{**x, "after": x["after"] + info["is_ad"]} for x in content.get("images") or []]


def picture_file(picture_id: str) -> tuple[bytes, str]:
    """图的内容和类型。发之前 recheck 查过图还在，这里只管取。"""
    pic = col("pictures").find_one({"picture_id": picture_id})
    if not pic:
        raise Refused("配图已经不在图片库里了")
    return bytes(pic["data"]), pic["kind"]


def body_html(content: dict[str, Any], info: dict[str, Any], upload: Callable[[str], str] | None = None) -> str:
    """正文的网页写法。upload：把一张图传到平台，返回它在那里的网址；不给就不带图。"""
    pics: dict[int, str] = {}
    for x in placed(content, info) if upload else []:
        url = upload(x["picture_id"])
        if not is_web(url):
            raise Unclear("图片传上去了，但是平台没有给图片的网址")
        pics[x["after"]] = pics.get(x["after"], "") + f'<figure><img src="{html.escape(url)}" alt="{html.escape(x["note"])}"></figure>'
    return "".join(to_html([p]) + pics.get(i, "") for i, p in enumerate(paragraphs(content, info), 1))


def post(url: str, body: Any = None, **kw: Any) -> dict[str, Any]:
    """发请求，返回平台给的 JSON。报错里不能有网址和请求内容，所以只写错误类型。"""
    if body is not None:  # 自己转：中文要原样发，不能变成 \\uXXXX
        kw |= {"content": json.dumps(body, ensure_ascii=False).encode(), "headers": {"Content-Type": "application/json; charset=utf-8"}}
    try:
        r = httpx.post(url, timeout=TIMEOUT_S, trust_env=False, **kw)  # 不走系统代理：公众号认服务器的 IP
    except Exception as exc:  # noqa: BLE001
        raise Unclear(f"和平台的连接断了或超时（{type(exc).__name__}）") from None
    if r.status_code in (401, 403, 429):
        raise AccountTrouble(f"平台拒绝了请求（HTTP {r.status_code}）")
    if r.status_code != 200:
        raise Unclear(f"平台没有正常回答（HTTP {r.status_code}）")
    try:
        out = r.json()
    except ValueError:
        out = None
    if not isinstance(out, dict):
        raise Unclear("平台的回答看不懂")
    return out


def raise_for(code: Any, message: Any, stop: dict[int, str], refuse: tuple[int, ...]) -> None:
    """按错误码分成三种。没见过的码算说不清。"""
    said = f"平台返回错误码 {code}" + (f"：{message}" if message else "")
    if code in stop:
        raise AccountTrouble(f"{stop[code]}（{said}）")
    if code in refuse:
        raise Refused(said)
    raise Unclear(said)
