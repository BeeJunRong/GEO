"""从网页源码里取出标题、摘要和正文段落。不执行脚本，所以看到的就是关掉脚本后的样子。"""
from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field

import lxml.html
from lxml import etree

from ..content.redlines import style_hides

_SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "title", "button", "select", "textarea"}
_NAV = {"nav", "footer", "aside"}
_NAV_ROLES = {"navigation", "contentinfo", "banner", "menu", "menubar"}
_INLINE = {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "del", "dfn", "em", "font", "i", "ins", "kbd", "label",
           "mark", "q", "s", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr", "img", "td", "th"}
# 只用网页上真会见到的编码：punycode 这类解起来极慢，能把服务器拖住
_CHARSETS = {"utf-8", "utf-16", "utf-16-le", "utf-16-be", "gb18030", "gbk", "gb2312", "big5", "big5hkscs", "hz", "ascii",
             "iso8859-1", "iso8859-15", "cp1252", "shift_jis", "cp932", "euc_jp", "euc_kr", "cp949"}
_META_CHARSET = re.compile(rb"charset\s*=\s*[\"']?([\w-]+)", re.I)


@dataclass
class PageText:
    title: str = ""
    summary: str = ""
    paragraphs: list[str] = field(default_factory=list)
    nav_chars: int = 0  # 导航、页脚和成片链接的字数
    has_script: bool = False


def _decode(html: bytes, declared: str | None) -> str:
    meta = _META_CHARSET.search(html[:4096])
    for name in (declared, meta and meta[1].decode("ascii")):
        if name:
            try:
                known = codecs.lookup(name).name
            except (LookupError, ValueError):
                continue
            if known in _CHARSETS:  # 标着 gb2312 的网页常有它没有的字，用范围更大的 gb18030 读
                return html.decode("gb18030" if known in ("gb2312", "gbk") else known, errors="replace")
    return html.decode("utf-8", errors="replace")


def _is_nav(el) -> bool:
    if el.tag in _NAV or el.get("role") in _NAV_ROLES:
        return True
    return el.tag == "header" and not any(a.tag in ("main", "article") for a in el.iterancestors())


def _skipped(el) -> bool:
    return (not isinstance(el.tag, str) or el.tag in _SKIP or el.get("hidden") is not None
            or style_hides(el.get("style") or ""))


def parse_page(html: bytes, encoding: str | None = None) -> PageText:
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", _decode(html, encoding)).replace("\x00", "")
    out = PageText()
    try:
        root = lxml.html.document_fromstring(text)
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        return out
    squash = lambda s: re.sub(r"\s+", " ", s or "").strip()  # noqa: E731
    out.title = squash(root.findtext(".//title"))
    out.summary = squash(next(iter(root.xpath("//meta[@name='description']/@content")), ""))
    out.has_script = root.find(".//script") is not None

    parts: list[str] = []
    link_chars = nav = links = 0

    def flush() -> None:
        nonlocal link_chars
        para = squash("".join(parts))
        if para:
            if nav or link_chars > len(para) / 2:  # 大半是链接的段落当作导航
                out.nav_chars += len(para)
            else:
                out.paragraphs.append(para)
        parts.clear()
        link_chars = 0

    def add(s: str | None) -> None:
        nonlocal link_chars
        if s:
            parts.append(s)
            link_chars += len(squash(s)) if links else 0

    walk = etree.iterwalk(root, events=("start", "end", "comment", "pi"))
    for event, el in walk:
        if event in ("comment", "pi"):
            add(el.tail)
            continue
        if _skipped(el):
            if event == "start":
                walk.skip_subtree()
            else:
                add(el.tail)
            continue
        block, is_nav, is_link = el.tag not in _INLINE, _is_nav(el), el.tag == "a"
        if event == "start":
            if block and el.tag != "dd":  # 参数名和参数值连成一段：表格按行，dt 接着 dd
                flush()
            nav += is_nav
            links += is_link
            add(el.text)
        else:
            if el.tag in ("td", "th", "dt"):
                add(" ")
            elif block:
                flush()
            nav -= is_nav
            links -= is_link
            add(el.tail)
    flush()
    return out
