"""文档解析：pdf/docx/xlsx → (locator, text) chunks。扫描版 PDF/OCR 不做。"""
from __future__ import annotations

import math
from pathlib import Path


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
    find = {"pdf": _hidden_pdf, "docx": _hidden_docx, "xlsx": _hidden_xlsx}.get(p.suffix.lower().lstrip("."))
    return find(p) if find else []


PARSERS = {"pdf": parse_pdf, "docx": parse_docx, "xlsx": parse_xlsx}


class UnreadableFile(ValueError):
    """格式不支持，或者文件坏了。接口层统一转 422。"""


def parse_file(path: str | Path) -> list[tuple[str, str]]:
    p = Path(path)
    parse = PARSERS.get(p.suffix.lower().lstrip("."))
    if not parse:
        raise UnreadableFile("资料没有导入：只支持 pdf、docx、xlsx。老格式的 doc、xls 请先另存为 docx、xlsx")
    try:
        return parse(p)
    except Exception as exc:  # noqa: BLE001  # 三个解析库各报各的错
        raise UnreadableFile("资料没有导入：文件打不开，可能已经损坏或加了密码。请重新另存为 pdf、docx 或 xlsx 再导入") from exc
