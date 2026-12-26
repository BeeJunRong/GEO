"""稿子导出成 Word 或 Markdown，发给客户看、存档（docs/08 §13）。

正文一个字不动。写明是第几版、审到哪一步，用了 AI 的在最后写明；后面附上引用的事实和出处，方便客户核对。
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from typing import Any
from urllib.parse import unquote

import docx
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from ..db import col
from ..jobs.quota import BEIJING
from ..publish.platforms.base import AD_LINE, AI_LINE, picture_file
from ..publish.records import info_of
from ..utils.soft_delete import live
from . import pictures
from .review import ReviewError, publish_block

FONT = "微软雅黑"
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # Word 文件里不能有的字符


def _where(source: str) -> str:
    """出处给客户看的写法：文件只写文件名。"""
    return unquote(source[6:].rsplit("#", 1)[0]) if source.startswith("doc://") else source


def _parts(draft: dict[str, Any]) -> dict[str, Any]:
    if draft.get("status") != "approved":
        raise ReviewError("内容还没写成，不能导出")
    images = draft.get("images") or []
    if lost := pictures.gone(images):
        raise ReviewError(f"有配图从图片库删掉了：{'、'.join(lost)}。先换掉它再导出")
    info, block = info_of(draft) or {}, publish_block(draft)
    facts = col("brand_facts").find(live({"fact_id": {"$in": draft.get("used_fact_ids") or []}}))
    return {
        "title": draft.get("title") or draft.get("question_text") or "稿子", "summary": draft.get("summary") or "", "body": draft.get("body_paragraphs") or [],
        "state": f"第 {draft.get('rev') or 1} 版，{'还没审完，不能发布' if block else '两项审核都通过'}。{datetime.now(BEIJING):%Y-%m-%d} 导出",
        "head": [AD_LINE] if info.get("is_ad") else [], "tail": [AI_LINE] if info.get("ai_used") or draft.get("prompt_version") else [],
        "images": [(x["after"], x["note"], *picture_file(x["picture_id"])) for x in images],
        "items": draft.get("items") or [], "facts": [(f["fact"], _where(f.get("source_url") or "")) for f in facts]}


def _rows(paragraph: str) -> list[list[str]] | None:
    """整段是一张表的，拆成格子；不是就返回 None。"""
    lines = [x.strip() for x in paragraph.split("\n") if x.strip()]
    if len(lines) < 2 or not all(x.startswith("|") for x in lines):
        return None
    return [[c.strip() for c in x.strip("|").split("|")] for x in lines if not re.fullmatch(r"[|\s:-]+", x)]


# ---- Word ----

def word(draft: dict[str, Any]) -> bytes:
    p, d = _parts(draft), docx.Document()
    for name in ("Normal", "Title", "Heading 2"):  # 中文字体要单独指定，不然 Word 用宋体代替
        style = d.styles[name]
        style.font.name = FONT
        style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    d.styles["Normal"].font.size, d.styles["Title"].font.size = Pt(11), Pt(20)
    d.styles["Normal"].paragraph_format.space_after = Pt(8)
    put = lambda text, style=None: d.add_paragraph(_BAD.sub("", text), style)  # noqa: E731

    def grey(text: str) -> None:
        for run in put(text).runs:
            run.font.size, run.font.color.rgb = Pt(9), RGBColor(0x80, 0x80, 0x80)

    put(p["title"], "Title")
    grey(p["state"])
    for text in [*p["head"], *([p["summary"]] if p["summary"] else [])]:
        put(text)
    for i, text in enumerate(p["body"], 1):
        if rows := _rows(text):
            table = d.add_table(len(rows), max(map(len, rows)), "Table Grid")
            for r, row in enumerate(rows):
                for c, cell in enumerate(row):
                    table.cell(r, c).text = _BAD.sub("", cell)
            d.add_paragraph()
        else:
            put(text)
        for after, note, data, _ in p["images"]:
            if after == i:
                pic = d.add_picture(io.BytesIO(data))
                if pic.width > Cm(14):
                    pic.width, pic.height = Cm(14), int(pic.height * Cm(14) / pic.width)
                grey(note)
    for x in p["items"]:
        put(x["title"], "Heading 2")
        for text in filter(None, (x["summary"], x["url"])):
            put(text)
    for text in p["tail"]:
        put(text)
    if p["facts"]:
        put("引用的事实和出处", "Heading 2")
        for fact, source in p["facts"]:
            put(f"{fact}（{source}）" if source else fact, "List Bullet")
    d.save(out := io.BytesIO())
    return out.getvalue()


# ---- Markdown ----

def markdown(draft: dict[str, Any]) -> tuple[bytes, str]:
    """返回 (内容, 后缀)。有配图的连图一起打包。"""
    p = _parts(draft)
    lines = lambda text: text if _rows(text) else re.sub(r" *\n", "  \n", text)  # noqa: E731  段内换行要写两个空格才会真的换行
    names = [f"配图{i}.{x[3].split('/')[1]}" for i, x in enumerate(p["images"], 1)]
    out = [f"# {p['title']}", f"> {p['state']}", *p["head"], *([p["summary"]] if p["summary"] else [])]
    for i, text in enumerate(p["body"], 1):
        out.append(lines(text))
        out += ["![" + re.sub(r"([\[\]])", r"\\\1", note) + f"]({name})"
                for (after, note, _, _), name in zip(p["images"], names) if after == i]
    out += [f"## [{x['title']}]({x['url']})" + (f"\n\n{x['summary']}" if x["summary"] else "") for x in p["items"]]
    out += p["tail"]
    if p["facts"]:
        out += ["## 引用的事实和出处", "\n".join(f"- {fact}（{source}）" if source else f"- {fact}" for fact, source in p["facts"])]
    text = ("\n\n".join(out) + "\n").encode()
    if not names:
        return text, "md"
    with zipfile.ZipFile(buf := io.BytesIO(), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("稿子.md", text)
        for name, x in zip(names, p["images"]):
            z.writestr(name, x[2])
    return buf.getvalue(), "zip"
