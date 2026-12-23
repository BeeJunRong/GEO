"""导入入库（幂等）：documents + doc_chunks + 候选事实（规则抽取，人工确认）。

docs/15 选项B：结构化事实卡为来源；doc 抽取的候选 confirmed=False，人工确认后入召回。
"""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..utils.soft_delete import live

from ..content.redlines import RedlineBlocked, blocked
from ..db import col
from ..utils.product_match import product_name
from .parsers import hidden_text, parse_file

_SENTENCE = re.compile(r"(?<=[。！？；])|\n")
_NUM = re.compile(r"\d+(?:\.\d+)?(?:元|万|亿|mm|mAh|fps|Hz|W|GB|TB|英寸)?")


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _refuse_redlines(path: Path, chunks: list[tuple[str, str]]) -> None:
    """有隐藏文字或写给 AI 的指令就整份不导入，防止资料里藏的话影响系统。"""
    bad = [(where, "有读者看不见的文字", text) for where, text in hidden_text(path)]
    bad += [(where, h.message, h.quote) for where, text in chunks for h in blocked(text)]
    if bad:
        where, why, quote = bad[0]
        raise RedlineBlocked(f"资料没有导入：{where} {why}「{quote[:80]}」，共 {len(bad)} 处。请和客户确认，删掉后重新导入。")


def import_document(path: str | Path, entity: str | None = None,
                    *, product_id: str, filename: str | None = None) -> dict[str, Any]:
    """filename 是给人看的文件名：网页上传的先存成临时文件，path 里不是原来的名字。"""
    entity = entity or product_name(product_id)
    p = Path(path)
    filename = filename or p.name
    fh = _file_hash(p)
    docs = col("documents")
    existing = docs.find_one(live({"file_hash": fh, "product_id": product_id}))
    if existing:
        return {"doc_id": existing["doc_id"], "reused": True, "chunks": 0, "candidate_facts": 0}

    chunks = parse_file(p)
    _refuse_redlines(p, chunks)
    doc_id = f"doc-{uuid.uuid4().hex[:8]}"
    docs.insert_one({"doc_id": doc_id, "product_id": product_id, "filename": filename,
                     "filetype": p.suffix.lower().lstrip("."), "file_hash": fh,
                     "imported_at": datetime.now(timezone.utc), "status": "imported"})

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
            "fact_type": "claim", "source_url": f"doc://{filename}#{locator}",
            "collected_at": datetime.now(timezone.utc), "conflict_flag": False,
            "input_mode": "doc_extract", "product_id": product_id, "source_type": "doc", "locator": locator,
            "doc_id": doc_id, "confirmed": False,
        })
        candidates += 1
    return {"doc_id": doc_id, "reused": False, "chunks": len(chunks), "candidate_facts": candidates,
            **({"notice": "PDF 里的白字查不出来，请人工看一眼"} if p.suffix.lower() == ".pdf" else {})}