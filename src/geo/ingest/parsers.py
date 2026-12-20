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


PARSERS = {"pdf": parse_pdf, "docx": parse_docx, "doc": parse_docx,
           "xlsx": parse_xlsx, "xls": parse_xlsx}


def parse_file(path: str | Path) -> list[tuple[str, str]]:
    p = Path(path)
    ext = p.suffix.lower().lstrip(".")
    if ext not in PARSERS:
        raise ValueError(f"unsupported filetype: {ext}")
    return PARSERS[ext](p)