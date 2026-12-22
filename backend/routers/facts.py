"""知识库(Facts)路由：列表/新增/冲突/裁决 + 文件导入 + 确认 + 文档/块。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel

from geo.db import col
from geo.facts.store import add_fact, list_facts, mark_conflict, resolve_conflict
from geo.ingest.store import import_document
from geo.rag.qa import answer_question

from ..deps import ADMIN, ANNOTATOR, FACT_REVIEWER, OPERATOR, STAFF, check_product, require_role

router = APIRouter(prefix="/facts", tags=["facts"])

_READ = require_role(*STAFF)                       # 知识库读：内部角色
_WRITE = require_role(ADMIN, OPERATOR, FACT_REVIEWER)  # 写/导入
_REVIEW = require_role(ADMIN, FACT_REVIEWER)       # 审核/裁决/删


class FactIn(BaseModel):
    entity: str
    fact: str
    fact_type: str
    source_url: str
    input_mode: str = "manual"


@router.get("")
def get_facts(entity: str | None = None, product_id: str = "p-huawei-phone",
              user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    fs = list_facts(entity)
    fs = [f for f in fs if f.get("product_id", "p-huawei-phone") == product_id]
    for f in fs:
        f["_id"] = str(f["_id"])
    return fs


@router.post("")
def post_fact(f: FactIn, product_id: str = "p-huawei-phone",
              user: dict = Depends(_WRITE)) -> dict[str, Any]:
    check_product(product_id, user)
    d = add_fact(f.entity, f.fact, f.fact_type, f.source_url, input_mode=f.input_mode, product_id=product_id)
    d["_id"] = str(d["_id"])
    return d


@router.post("/import")
async def post_import(file: UploadFile = File(...), entity: str = "华为手机",
                      product_id: str = "p-huawei-phone",
                      user: dict = Depends(_WRITE)) -> dict[str, Any]:
    check_product(product_id, user)
    suffix = Path(file.filename or "f").suffix or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    try:
        return import_document(tmp_path, entity=entity, product_id=product_id)
    finally:
        os.unlink(tmp_path)


@router.get("/documents")
def get_documents(product_id: str = "p-huawei-phone",
                  user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ds = list(col("documents").find({"product_id": product_id}))
    for d in ds:
        d["_id"] = str(d["_id"])
    return ds


@router.get("/chunks")
def get_chunks(doc_id: str | None = None, user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    q = {"doc_id": doc_id} if doc_id else {}
    cs = list(col("doc_chunks").find(q).limit(200))
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.post("/conflict")
def post_conflict(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    mark_conflict(fact_id)
    return {"ok": True}


@router.post("/resolve")
def post_resolve(fact_id: str, keep_id: str, user: dict = Depends(_REVIEW)) -> dict:
    resolve_conflict(fact_id, keep_id)
    return {"ok": True}


@router.post("/{fact_id}/confirm")
def post_confirm(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    col("brand_facts").update_one({"fact_id": fact_id}, {"$set": {"confirmed": True}})
    return {"ok": True}


class AskIn(BaseModel):
    question: str
    entity: str | None = None
    product_id: str = "p-huawei-phone"


@router.post("/ask")
def post_ask(a: AskIn, user: dict = Depends(_READ)) -> dict[str, Any]:
    check_product(a.product_id, user)
    return answer_question(a.question, a.entity, product_id=a.product_id)


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str, user: dict = Depends(_REVIEW)) -> dict:
    col("doc_chunks").delete_many({"doc_id": doc_id})
    col("brand_facts").delete_many({"doc_id": doc_id, "source_type": "doc"})
    col("documents").delete_one({"doc_id": doc_id})
    return {"ok": True}


@router.delete("/{fact_id}")
def delete_fact(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    col("brand_facts").delete_one({"fact_id": fact_id})
    return {"ok": True}


@router.post("/ask/stream")
def post_ask_stream(a: AskIn, user: dict = Depends(_READ)):
    check_product(a.product_id, user)
    import json as _json
    from fastapi.responses import StreamingResponse
    from geo.config import get_settings
    from geo.llm.client import LLMError, stream_chat
    from geo.rag.qa import QA_SYSTEM_TEXT, _build_user, recall

    def gen():
        hits, sources, extractive = recall(a.question, product_id=a.product_id)
        yield f"event: sources\ndata: {_json.dumps(sources, ensure_ascii=False)}\n\n"
        if get_settings().qa_mode == "generative" and hits:
            try:
                for chunk in stream_chat(QA_SYSTEM_TEXT, _build_user(a.question, hits)):
                    yield f"event: delta\ndata: {_json.dumps(chunk, ensure_ascii=False)}\n\n"
            except Exception:  # LLMError/httpx 传输错误均回退抽取式，避免流式 500
                yield f"event: delta\ndata: {_json.dumps(extractive, ensure_ascii=False)}\n\n"
        else:
            yield f"event: delta\ndata: {_json.dumps(extractive, ensure_ascii=False)}\n\n"
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")