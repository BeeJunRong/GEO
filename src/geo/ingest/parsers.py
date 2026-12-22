"""文档解析：pdf/docx/xlsx → (locator, text) chunks。扫描版 PDF/OCR 不做。"""
from __future__ import annotations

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


def _hidden_docx(path: Path) -> list[tuple[str, str]]:
    """Word 里读者看不见的字：设了「隐藏」、字号不超过 2 磅、白字白底。

    只查正文段落的白字：表格的底色常写在表格样式里，查不准。
    """
    import docx
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    found: list[tuple[str, str]] = []
    d = docx.Document(str(path))
    cells = [(f"table{ti}!row{ri}", p) for ti, t in enumerate(d.tables, 1)
             for ri, row in enumerate(t.rows, 1) for c in row.cells for p in c.paragraphs]
    for where, p in [(f"para{i}", p) for i, p in enumerate(d.paragraphs, 1)] + cells:
        shaded = where.startswith("table") or next(p._p.iter(qn("w:shd"), qn("w:highlight")), None) is not None
        for run in p.runs:
            f = run.font
            white = f.color.rgb == RGBColor(255, 255, 255) and not shaded
            if run.text.strip() and (f.hidden or white or (f.size is not None and f.size <= Pt(2))):
                found.append((where, run.text.strip()))
    return found


def _hidden_xlsx(path: Path) -> list[tuple[str, str]]:
    """Excel 里没有底色的白字。隐藏的行列和工作表不算，正常表格也常用。"""
    import openpyxl

    def white(color) -> bool:  # 从调色板选的白色存成 theme 0，不是色值
        return color is not None and (color.theme == 0 if color.type == "theme" else color.rgb == "FFFFFFFF")

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    return [(f"{ws.title}!row{ri}", c.value.strip())
            for ws in wb.worksheets for ri, row in enumerate(ws.iter_rows(), 1) for c in row
            if isinstance(c.value, str) and c.value.strip()
            and white(c.font.color) and c.fill.fill_type is None]


def hidden_text(path: str | Path) -> list[tuple[str, str]]:
    """文件里读者看不见的文字 [(位置, 文字)]。PDF 查不出来，只能靠文字规则。"""
    p = Path(path)
    find = {"docx": _hidden_docx, "xlsx": _hidden_xlsx}.get(p.suffix.lower().lstrip("."))
    return find(p) if find else []


PARSERS = {"pdf": parse_pdf, "docx": parse_docx, "doc": parse_docx,
           "xlsx": parse_xlsx, "xls": parse_xlsx}


def parse_file(path: str | Path) -> list[tuple[str, str]]:
    p = Path(path)
    ext = p.suffix.lower().lstrip(".")
    if ext not in PARSERS:
        raise ValueError(f"unsupported filetype: {ext}")
    return PARSERS[ext](p)