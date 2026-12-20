"""知识库(Facts)路由：列表/新增/冲突/裁决 + 文件导入 + 确认 + 文档/块。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, UploadFile
from pydantic import BaseModel

from geo.db import col
from geo.facts.store import add_fact, list_facts, mark_conflict, resolve_conflict
from geo.ingest.store import import_document
from geo.rag.qa import answer_question

router = APIRouter(prefix="/facts", tags=["facts"])


class FactIn(BaseModel):
    entity: str
    fact: str
    fact_type: str
    source_url: str
    input_mode: str = "manual"


@router.get("")
def get_facts(entity: str | None = None) -> list[dict[str, Any]]:
    fs = list_facts(entity)
    for f in fs:
        f["_id"] = str(f["_id"])
    return fs


@router.post("")
def post_fact(f: FactIn) -> dict[str, Any]:
    d = add_fact(f.entity, f.fact, f.fact_type, f.source_url, input_mode=f.input_mode)
    d["_id"] = str(d["_id"])
    return d


@router.post("/import")
async def post_import(file: UploadFile = File(...), entity: str = "华为手机") -> dict[str, Any]:
    suffix = Path(file.filename or "f").suffix or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    try:
        return import_document(tmp_path, entity=entity)
    finally:
        os.unlink(tmp_path)


@router.get("/documents")
def get_documents() -> list[dict[str, Any]]:
    ds = list(col("documents").find())
    for d in ds:
        d["_id"] = str(d["_id"])
    return ds


@router.get("/chunks")
def get_chunks(doc_id: str | None = None) -> list[dict[str, Any]]:
    q = {"doc_id": doc_id} if doc_id else {}
    cs = list(col("doc_chunks").find(q).limit(200))
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.post("/conflict")
def post_conflict(fact_id: str) -> dict:
    mark_conflict(fact_id)
    return {"ok": True}


@router.post("/resolve")
def post_resolve(fact_id: str, keep_id: str) -> dict:
    resolve_conflict(fact_id, keep_id)
    return {"ok": True}


@router.post("/{fact_id}/confirm")
def post_confirm(fact_id: str) -> dict:
    col("brand_facts").update_one({"fact_id": fact_id}, {"$set": {"confirmed": True}})
    return {"ok": True}


class AskIn(BaseModel):
    question: str
    entity: str | None = None


@router.post("/ask")
def post_ask(a: AskIn) -> dict[str, Any]:
    return answer_question(a.question, a.entity)


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str) -> dict:
    col("doc_chunks").delete_many({"doc_id": doc_id})
    col("brand_facts").delete_many({"doc_id": doc_id, "source_type": "doc"})
    col("documents").delete_one({"doc_id": doc_id})
    return {"ok": True}


@router.delete("/{fact_id}")
def delete_fact(fact_id: str) -> dict:
    col("brand_facts").delete_one({"fact_id": fact_id})
    return {"ok": True}


@router.post("/ask/stream")
def post_ask_stream(a: AskIn):
    import json as _json
    from fastapi.responses import StreamingResponse
    from geo.config import get_settings
    from geo.llm.client import LLMError, stream_chat
    from geo.rag.qa import QA_SYSTEM_TEXT, _build_user, recall

    def gen():
        hits, sources, extractive = recall(a.question)
        yield f"event: sources\ndata: {_json.dumps(sources, ensure_ascii=False)}\n\n"
        if get_settings().qa_mode == "generative" and hits:
            try:
                for chunk in stream_chat(QA_SYSTEM_TEXT, _build_user(a.question, hits)):
                    yield f"event: delta\ndata: {_json.dumps(chunk, ensure_ascii=False)}\n\n"
            except LLMError:
                yield f"event: delta\ndata: {_json.dumps(extractive, ensure_ascii=False)}\n\n"
        else:
            yield f"event: delta\ndata: {_json.dumps(extractive, ensure_ascii=False)}\n\n"
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")