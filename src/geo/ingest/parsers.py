"""文档解析：pdf/docx/xlsx/pptx/txt/md → (locator, text) chunks。扫描版 PDF/OCR 不做。"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Iterator

from ..content.redlines import blocked


def parse_pdf(path: Path) -> list[tuple[str, str]]:
    from pypdf import PdfReader
    chunks: list[tuple[str, str]] = []
    for i, page in enumerate(PdfReader(str(path)).pages, 1):
        txt = (page.extract_text() or "").strip()
        if txt:
            chunks.append((f"page{i}", txt))
    return chunks


def parse_docx(path: Path) -> list[tuple[str, str]]:
    import docx
    d = docx.Document(str(path))
    chunks: list[tuple[str, str]] = []
    for i, p in enumerate(d.paragraphs, 1):
        t = p.text.strip()
        if t:
            chunks.append((f"para{i}", t))
    for ti, table in enumerate(d.tables, 1):
        for ri, row in enumerate(table.rows, 1):
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                chunks.append((f"table{ti}!row{ri}", " | ".join(cells)))
    return chunks


def parse_xlsx(path: Path) -> list[tuple[str, str]]:
    import openpyxl
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    chunks: list[tuple[str, str]] = []
    for ws in wb.worksheets:
        for ri, row in enumerate(ws.iter_rows(values_only=True), 1):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                chunks.append((f"{ws.title}!row{ri}", " | ".join(cells)))
    return chunks


def _shapes(shapes: Any) -> Iterator[Any]:
    """一页里的每个图形，组合里面的也逐个给。组合本身也给，用来看它藏没藏。"""
    for s in shapes:
        yield s
        if hasattr(s, "shapes"):
            yield from _shapes(s.shapes)


def _shown(path: Path) -> tuple[list[tuple[int, Any]], int, Any]:
    """放映时看得到的幻灯片 [(第几页, 页)]、隐藏了几页、整个文件。"""
    from pptx import Presentation
    from pptx.oxml.ns import qn
    deck = Presentation(str(path))
    slides = list(enumerate(deck.slides, 1))
    for _, s in slides:
        for ink in list(s._element.iter(qn("p:contentPart"))):  # 手写的批注没有字，库遇到它会报错
            ink.getparent().remove(ink)
    shown = [(i, s) for i, s in slides if s._element.get("show") not in ("0", "false")]
    return shown, len(slides) - len(shown), deck


def _smart_art(slide: Any) -> list[str]:
    """SmartArt 的字存在单独的部件里，不在图形上。"""
    from lxml import etree
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    parts = [r.target_part.blob for r in slide.part.rels.values() if not r.is_external and r.reltype.endswith("/diagramData")]
    safe = etree.XMLParser(resolve_entities=False, no_network=True)
    return ["".join(t.text or "" for t in p.iter(f"{a}t")) for blob in parts for p in etree.fromstring(blob, safe).iter(f"{a}p")]


def parse_pptx(path: Path) -> list[tuple[str, str]]:
    """一页一段。隐藏的页和备注不读：那是给讲的人看的，不是给客户的读者看的。"""
    chunks: list[tuple[str, str]] = []
    for i, slide in _shown(path)[0]:
        lines: list[str] = []
        for s in _shapes(slide.shapes):
            if s.has_text_frame:
                lines += [p.text for p in s.text_frame.paragraphs]
            if getattr(s, "has_table", False):
                lines += [" | ".join(c.text.strip() for c in row.cells if c.text.strip()) for row in s.table.rows]
        text = "\n".join(x for line in lines + _smart_art(slide) if (x := " ".join(line.split())))  # 段落里的换行只是排版，不能把一句话切成两句
        if text:
            chunks.append((f"slide{i}", text))
    return chunks


def _hidden_pptx(path: Path) -> list[tuple[str, str]]:
    """PPT 里设了隐藏的、放在页面外面的、字号不超过 2 磅的字。白字查不出来：深色底配白字是正常排版。"""
    from pptx.oxml.ns import qn
    from pptx.util import Pt
    shown, _, deck = _shown(path)
    found: list[tuple[str, str]] = []
    for i, slide in shown:
        for s in slide.shapes:
            off = s.left is not None and s.top is not None and (
                s.left + s.width <= 0 or s.top + s.height <= 0 or s.left >= deck.slide_width or s.top >= deck.slide_height)
            for x in _shapes([s]):
                off = off or x._element.find(f".//{qn('p:cNvPr')}").get("hidden") in ("1", "true")
                frames = [x.text_frame] if x.has_text_frame else [c.text_frame for r in x.table.rows for c in r.cells] if getattr(x, "has_table", False) else []
                found += [(f"slide{i}", r.text.strip()) for f in frames for p in f.paragraphs for r in p.runs
                          if r.text.strip() and (off or (r.font.size is not None and r.font.size <= Pt(2)))]
    return found


class UnreadableFile(ValueError):
    """格式不支持，或者文件坏了。接口层统一转 422。"""


def _read_text(path: Path) -> str:
    """记事本存的文件不写明编码：先看开头的标记，再试 UTF-8 和 GB18030。"""
    raw = path.read_bytes()
    for code in ["utf-16"] if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ["utf-8-sig", "gb18030"]:
        try:
            text = raw.decode(code)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text.replace("\r\n", "\n").replace("\r", "\n")
    raise UnreadableFile("资料没有导入：读不出文字，这可能不是文字文件。用记事本打开，另存为 UTF-8 再导入")


def _blocks(lines: list[str]) -> list[tuple[str, str]]:
    """空行隔开的算一段，位置写第几行开始。"""
    out: list[tuple[str, str]] = []
    start, part = 0, []
    for n, line in enumerate([*lines, ""], 1):
        if line.strip():
            start = start if part else n
            part.append(line.strip())
        elif part:
            out.append((f"line{start}", "\n".join(part)))
            part = []
    return out


def parse_txt(path: Path) -> list[tuple[str, str]]:
    return _blocks(_read_text(path).split("\n"))


_MD_NOTE = re.compile(r"<!--.*?(?:-->|\Z)|^[ \t]*\[[^\]\n]{0,300}\]:[^\n]*$", re.S | re.M)  # 注释和链接的定义，读者看不到


def _md_text(path: Path) -> str:
    """去掉开头的设置和注释，行数不变，位置才对得上。"""
    text = _read_text(path)
    if head := re.match(r"---\n[A-Za-z_-]+:.*?\n---(?=\n|\Z)", text, re.S):  # 只有一条横线的不算设置
        text = "\n" * head[0].count("\n") + text[head.end():]
    return _MD_NOTE.sub(lambda m: "\n" * m[0].count("\n"), text)


def _md_line(line: str) -> str:
    """一行 Markdown 去掉排版的记号，留下读者看到的字。"""
    if re.fullmatch(r"\s*(?:```.*|~~~.*|[-*_=\s]{3,}|\|?(?:\s*:?-+:?\s*\|)+(?:\s*:?-+:?\s*)?)", line):
        return ""
    line = re.sub(r"^\s*(?:>\s*)*(?:#{1,6}\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)?", "", line)
    line = re.sub(r"!\[[^\[\]]{0,300}\]\([^()]{0,1000}\)", "", line)
    line = re.sub(r"\[([^\[\]]{0,300})\]\([^()]{0,1000}\)", r"\1", line)
    line = re.sub(r"</?[a-zA-Z][^<>]{0,1000}>", "", line)
    line = re.sub(r"\*{2,3}|`+|~~|(?<!\w)_{1,3}(?=\S)|(?<=\S)_{1,3}(?!\w)", "", line)
    line = re.sub(r"(?<!\d)\*(?![\s*])([^*]{1,300})(?<!\s)\*(?!\d)", r"\1", line)  # 尺寸 20*30*40 里的不是记号
    if line.strip().startswith("|"):
        line = " | ".join(c.strip() for c in line.strip().strip("|").split("|") if c.strip())
    return line


def parse_md(path: Path) -> list[tuple[str, str]]:
    lines = _md_text(path).split("\n")
    # 表格的分隔行去掉后是空的，补上记号，免得表头和内容被切成两段
    rows = [_md_line(x) or ("|" if x.strip().startswith("|") else "") for x in lines]
    return [(where, text) for where, part in _blocks(rows) if (text := "\n".join(x for x in part.split("\n") if x != "|"))]


def _hidden_md(path: Path) -> list[tuple[str, str]]:
    """Markdown 里能写网页标签，藏字的写法和网页一样。"""
    return [("文件里", h.quote) for h in blocked(re.sub(r"\n\s*\n", "\n", _md_text(path))) if h.rule == "hidden"]


def notice(path: str | Path, chunks: int) -> str:
    """导入以后要提醒人看一眼的；没有时返回空串。"""
    kind, out = Path(path).suffix.lower(), []
    if kind == ".pdf":
        out.append("PDF 里的白字查不出来，请人工看一眼")
    if kind == ".pptx":
        hidden = _shown(Path(path))[1]
        out.append("PPT 的备注、图表和图片里的字没有读，和底色一样的字查不出来，请人工看一眼")
        out += [f"有 {hidden} 张隐藏的幻灯片没有导入"] if hidden else []
    if not chunks and kind in (".pdf", ".pptx"):
        out.append("这份文件没有读到字，可能整页都是图片")
    return "；".join(out)


def _near_white(rgb: str) -> bool:
    """FFFFFF 或只差一点的颜色，例如 FEFEFE。"""
    return all(int(rgb[i:i + 2], 16) >= 0xF0 for i in (0, 2, 4))


def _hidden_docx(path: Path) -> list[tuple[str, str]]:
    """Word 里读者看不见的字：设了「隐藏」、字号不超过 2 磅、白字白底。

    只查正文段落的白字：表格的底色常写在表格样式里，查不准。
    """
    import docx
    from docx.oxml.ns import qn
    from docx.shared import Pt

    found: list[tuple[str, str]] = []
    d = docx.Document(str(path))
    cells = [(f"table{ti}!row{ri}", p) for ti, t in enumerate(d.tables, 1)
             for ri, row in enumerate(t.rows, 1) for c in row.cells for p in c.paragraphs]
    for where, p in [(f"para{i}", p) for i, p in enumerate(d.paragraphs, 1)] + cells:
        shaded = where.startswith("table") or next(p._p.iter(qn("w:shd"), qn("w:highlight")), None) is not None
        for run in (r for x in p.iter_inner_content() for r in getattr(x, "runs", [x])):  # 链接里的字不在 p.runs 里
            fonts = [run.font, run.style.font, p.style.font]  # 自己没设的，看字符样式和段落样式
            hidden = next((f.hidden for f in fonts if f.hidden is not None), False)
            size = next((f.size for f in fonts if f.size is not None), None)
            rgb = next((f.color.rgb for f in fonts if f.color.type is not None), None)
            white = rgb is not None and _near_white(str(rgb)) and not shaded
            if run.text.strip() and (hidden or white or (size is not None and size <= Pt(2))):
                found.append((where, run.text.strip()))
    return found


def _hidden_xlsx(path: Path) -> list[tuple[str, str]]:
    """Excel 里没有底色的白字。隐藏的行列和工作表不算，正常表格也常用。"""
    import openpyxl

    def white(color) -> bool:  # 从调色板选的白色存成 theme 0，不是色值
        if color is None or color.type not in ("theme", "rgb"):
            return False
        return color.theme == 0 if color.type == "theme" else _near_white(color.rgb[-6:])

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        return [(f"{ws.title}!row{ri}", c.value.strip())
                for ws in wb.worksheets for ri, row in enumerate(ws.iter_rows(), 1) for c in row
                if isinstance(c.value, str) and c.value.strip()
                and white(c.font.color) and c.fill.fill_type is None]
    finally:
        wb.close()  # 只读方式打开的不会自己关，Windows 上文件会删不掉


def _hidden_pdf(path: Path) -> list[tuple[str, str]]:
    """PDF 里实际显示不到 2 磅的字。白字查不出来，导入后提醒人看一眼。"""
    from pypdf import PdfReader
    found: list[tuple[str, str]] = []
    for i, page in enumerate(PdfReader(str(path)).pages, 1):
        outer = [float(page.user_unit)]  # 嵌在图形里的字，还要乘上图形本身的缩放
        drawn: list[float] = []  # 每次画字时的缩放：同一行里可能只有后半段缩小了

        def scale(cm, tm) -> float:
            return outer[-1] * math.hypot(tm[2] * cm[0] + tm[3] * cm[2], tm[2] * cm[1] + tm[3] * cm[3])

        def enter(op, _args, cm, _tm) -> None:
            if op == b"Do":
                outer.append(outer[-1] * math.hypot(cm[2], cm[3]))

        def leave(op, _args, cm, tm) -> None:
            if op == b"Do":
                outer.pop()
            elif op in (b"Tj", b"TJ", b"'", b'"'):
                drawn.append(scale(cm, tm))

        def show(text, cm, tm, _font, size) -> None:
            if text.strip() and abs(size) * min([*drawn, scale(cm, tm)]) < 2:
                found.append((f"page{i}", text.strip()))
            drawn.clear()
        page.extract_text(visitor_operand_before=enter, visitor_operand_after=leave, visitor_text=show)
    return found


def hidden_text(path: str | Path) -> list[tuple[str, str]]:
    """文件里读者看不见的文字 [(位置, 文字)]。"""
    p = Path(path)
    find = {"pdf": _hidden_pdf, "docx": _hidden_docx, "xlsx": _hidden_xlsx, "pptx": _hidden_pptx, "md": _hidden_md}.get(p.suffix.lower().lstrip("."))
    return find(p) if find else []


PARSERS = {"pdf": parse_pdf, "docx": parse_docx, "xlsx": parse_xlsx, "pptx": parse_pptx, "txt": parse_txt, "md": parse_md}


def parse_file(path: str | Path) -> list[tuple[str, str]]:
    p = Path(path)
    parse = PARSERS.get(p.suffix.lower().lstrip("."))
    if not parse:
        raise UnreadableFile("资料没有导入：只支持 pdf、docx、xlsx、pptx、txt、md。老格式的 doc、xls、ppt 请先另存为 docx、xlsx、pptx")
    try:
        return parse(p)
    except UnreadableFile:
        raise
    except Exception as exc:  # noqa: BLE001  # 几个解析库各报各的错
        raise UnreadableFile("资料没有导入：文件打不开，可能已经损坏或加了密码。请重新另存为 pdf、docx、xlsx 或 pptx 再导入") from exc
