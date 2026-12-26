"""导入入库（幂等）：文件或网页 → documents + doc_chunks + 候选事实（规则抽取，人工确认）。

docs/15 选项B：结构化事实卡为来源；doc 抽取的候选 confirmed=False，人工确认后入召回。
"""
from __future__ import annotations

import hashlib
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..content.redlines import RedlineBlocked, blocked
from ..db import col
from ..diagnosis.fetch import MAX_BYTES, fetch_page
from ..diagnosis.page import parse_page
from ..report.rivals import config
from ..report.sources import main_site
from ..utils.product_match import product_name
from ..utils.soft_delete import audit, live
from .parsers import UnreadableFile, hidden_text, notice, parse_file

PAGES = 10  # 一次最多读几个网页
_SENTENCE = re.compile(r"(?<=[。！？；])|\n")
_NUM = re.compile(r"\d+(?:\.\d+)?(?:元|万|亿|mm|mAh|fps|Hz|W|GB|TB|英寸)?")


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _refuse_redlines(unseen: list[tuple[str, str]], chunks: list[tuple[str, str]]) -> None:
    """有隐藏文字或写给 AI 的指令就整份不导入，防止资料里藏的话影响系统。"""
    bad = [(where, "有读者看不见的文字", text) for where, text in unseen]
    bad += [(where, h.message, h.quote) for where, text in chunks for h in blocked(text)]
    if bad:
        where, why, quote = bad[0]
        raise RedlineBlocked(f"资料没有导入：{where} {why}「{quote[:80]}」，共 {len(bad)} 处。请和客户确认，删掉后重新导入。")


def import_document(path: str | Path, entity: str | None = None,
                    *, product_id: str, filename: str | None = None) -> dict[str, Any]:
    """filename 是给人看的文件名：网页上传的先存成临时文件，path 里不是原来的名字。"""
    p = Path(path)
    filename = filename or p.name
    fh = _file_hash(p)
    if old := _imported(product_id, fh):
        return old
    chunks = parse_file(p)
    _refuse_redlines(hidden_text(p), chunks)
    return _save({"product_id": product_id, "filename": filename, "filetype": p.suffix.lower().lstrip("."), "file_hash": fh},
                 chunks, entity or product_name(product_id), notice(p, len(chunks)), lambda where: f"doc://{filename}#{where}")


def _imported(product_id: str, file_hash: str) -> dict[str, Any] | None:
    old = col("documents").find_one(live({"file_hash": file_hash, "product_id": product_id}))
    return {"doc_id": old["doc_id"], "reused": True, "chunks": 0, "candidate_facts": 0} if old else None


def _save(doc: dict[str, Any], chunks: list[tuple[str, str]], entity: str, tip: str, source: Callable[[str], str]) -> dict[str, Any]:
    """存文件、分段和待确认的事实。source：一段的位置 -> 写在事实上的来源。"""
    doc_id, product_id = f"doc-{uuid.uuid4().hex[:8]}", doc["product_id"]
    col("documents").insert_one({"doc_id": doc_id, **doc, "imported_at": datetime.now(timezone.utc), "status": "imported"})

    cchunks = col("doc_chunks")
    for locator, text in chunks:
        cchunks.insert_one({"chunk_id": f"chk-{uuid.uuid4().hex[:8]}", "product_id": product_id, "doc_id": doc_id,
                            "locator": locator, "text": text})

    facts = col("brand_facts")
    candidates = 0
    # 按整句取，不截断：半句话当事实，会把对的回答判成错
    for locator, fact in ((where, s.strip()) for where, text in chunks for s in _SENTENCE.split(text)):
        if not _NUM.search(fact) or len(fact) < 6:
            continue  # 无数字的不作候选事实
        if facts.find_one(live({"fact": fact, "product_id": product_id})):
            continue
        facts.insert_one({
            "fact_id": f"f-{uuid.uuid4().hex[:8]}", "entity": entity, "fact": fact,
            "fact_type": "claim", "source_url": source(locator),
            "collected_at": datetime.now(timezone.utc), "conflict_flag": False,
            "input_mode": "doc_extract", "product_id": product_id, "source_type": "doc", "locator": locator,
            "doc_id": doc_id, "confirmed": False,
        })
        candidates += 1
    return {"doc_id": doc_id, "reused": False, "chunks": len(chunks), "candidate_facts": candidates,
            **({"notice": tip} if tip else {})}


def import_pages(urls: list[str], entity: str | None = None, *, product_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
    """读几个网页，每个单独算，一个读不了不影响别的。只读网页上的字，不执行脚本，也不顺着链接往下读。"""
    ours = set(config(product_id)["domains"])
    with ThreadPoolExecutor(5) as pool:
        pages = list(pool.map(lambda u: fetch_page(u), urls))
    rows = []
    for url, page in zip(urls, pages):
        try:
            if page.error or page.status != 200:
                raise UnreadableFile(page.error or f"网站返回 {page.status}，没有给网页")
            text = parse_page(page.html, page.encoding)
            chunks = [(f"p{i}", t) for i, t in enumerate(text.paragraphs, 1)]
            if not chunks:
                raise UnreadableFile("没有读到正文。" + ("内容可能要靠脚本显示，请把文字复制到 Word 里导入" if text.has_script else "字可能都在图片里"))
            _refuse_redlines([], chunks)
            tip = [] if main_site(page.url) in ours else ["不是登记过的官网，确认事实时看清楚是谁说的"]
            tip += ["网页太长，只读了前面的部分"] if len(page.html) >= MAX_BYTES else []
            title = text.title or page.url
            digest = hashlib.sha256("\n".join([page.url, *(t for _, t in chunks)]).encode()).hexdigest()[:16]
            res = _imported(product_id, digest) or _save(
                {"product_id": product_id, "filename": title[:200], "filetype": "web", "file_hash": digest, "url": page.url},
                chunks, entity or product_name(product_id), "", lambda _: page.url)
            if not res["reused"]:
                audit("document_imported", actor=user, target=page.url, detail={"product_id": product_id, **{k: res[k] for k in ("candidate_facts", "chunks")}})
            rows.append({"url": url, "ok": True, "title": title, "why": "", **res, "notice": "；".join(tip)})
        except (UnreadableFile, RedlineBlocked) as exc:
            rows.append({"url": url, "ok": False, "why": str(exc)})
    return rows