"""知识库(Facts)路由：列表/新增/冲突/裁决 + 文件导入 + 确认 + 文档/块。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel

from geo.db import col
from geo.facts.store import add_fact, list_facts, mark_conflict, resolve_conflict
from geo.ingest.store import import_document
from geo.rag.qa import answer_question
from geo.utils.product_match import BASELINE_PRODUCT_ID
from geo.utils.soft_delete import audit, live

from ..deps import ADMIN, ANNOTATOR, FACT_REVIEWER, OPERATOR, STAFF, check_doc, check_product, require_role

router = APIRouter(prefix="/facts", tags=["facts"])

_READ = require_role(*STAFF)                       # 知识库读：内部角色
_WRITE = require_role(ADMIN, OPERATOR, FACT_REVIEWER)  # 写/导入
_REVIEW = require_role(ADMIN, FACT_REVIEWER)       # 审核/裁决/删


class FactIn(BaseModel):
    entity: str = ""
    fact: str
    fact_type: str
    source_url: str
    input_mode: str = "manual"


def _resolve_entity(entity: str, product_id: str, user: dict) -> tuple[str, str]:
    """只允许在当前产品内解析实体；输入其他产品的名称/别名时拒绝，不静默改写作用域。"""
    from fastapi import HTTPException
    from geo.utils.product_match import match_product
    check_product(product_id, user)
    prod = col("products").find_one(live({"product_id": product_id})) or {}
    if not prod:
        raise HTTPException(status_code=404, detail="产品不存在或已删除")
    ent = (entity or "").strip()
    if not ent:
        return prod.get("name") or "", product_id
    matched = match_product(ent)
    if not matched:
        raise HTTPException(status_code=422, detail=(
            f"实体「{ent}」未匹配到真实产品：请先在左侧新建产品，或使用已有产品的名称/别名"))
    if matched["product_id"] != product_id:
        raise HTTPException(status_code=422, detail="实体不属于当前产品，请先切换到对应产品")
    return matched.get("name") or ent, product_id


@router.get("")
def get_facts(entity: str | None = None, product_id: str = Query(...),
              user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    from geo.utils.product_match import match_product
    if entity:
        matched = match_product(entity)
        entity = matched["name"] if matched and matched.get("name") else entity
    fs = list_facts(entity)
    fs = [f for f in fs if (f.get("product_id") or BASELINE_PRODUCT_ID) == product_id]
    for f in fs:
        f["_id"] = str(f["_id"])
    return fs


@router.post("")
def post_fact(f: FactIn, product_id: str = Query(...),
              user: dict = Depends(_WRITE)) -> dict[str, Any]:
    ent, pid = _resolve_entity(f.entity, product_id, user)
    d = add_fact(ent, f.fact, f.fact_type, f.source_url, input_mode=f.input_mode, product_id=pid)
    d["_id"] = str(d["_id"])
    return d


@router.post("/import")
async def post_import(file: UploadFile = File(...), entity: str = "",
                      product_id: str = Query(...),
                      user: dict = Depends(_WRITE)) -> dict[str, Any]:
    ent, pid = _resolve_entity(entity, product_id, user)
    suffix = Path(file.filename or "f").suffix or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    try:
        res = import_document(tmp_path, entity=ent, product_id=pid)
        audit("document_imported", actor=user, target=file.filename,
              detail={"entity": ent, "product_id": pid,
                      "facts": res.get("facts"), "chunks": res.get("chunks")})
        return res
    finally:
        os.unlink(tmp_path)


@router.get("/documents")
def get_documents(product_id: str = Query(...),
                  user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ds = list(col("documents").find(live({"product_id": product_id})))
    for d in ds:
        d["_id"] = str(d["_id"])
    return ds


@router.get("/chunks")
def get_chunks(doc_id: str | None = None, product_id: str = Query(...),
               user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    q = {"product_id": product_id, **({"doc_id": doc_id} if doc_id else {})}
    cs = list(col("doc_chunks").find(live(q)).limit(200))
    for c in cs:
        c["_id"] = str(c["_id"])
    return cs


@router.post("/conflict")
def post_conflict(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    check_doc("brand_facts", {"fact_id": fact_id}, user)
    mark_conflict(fact_id)
    audit("fact_conflict_marked", actor=user, target=fact_id)
    return {"ok": True}


@router.post("/resolve")
def post_resolve(fact_id: str, keep_id: str, user: dict = Depends(_REVIEW)) -> dict:
    for fid in (fact_id, keep_id):
        check_doc("brand_facts", {"fact_id": fid}, user)
    resolve_conflict(fact_id, keep_id)
    audit("fact_conflict_resolved", actor=user, target=fact_id, detail={"keep_id": keep_id})
    return {"ok": True}


@router.post("/{fact_id}/confirm")
def post_confirm(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    check_doc("brand_facts", {"fact_id": fact_id}, user)
    col("brand_facts").update_one({"fact_id": fact_id}, {"$set": {"confirmed": True}})
    audit("fact_confirmed", actor=user, target=fact_id)
    return {"ok": True}


@router.post("/confirm_all")
def post_confirm_all(product_id: str = Query(...),
                     user: dict = Depends(_REVIEW)) -> dict:
    """批量确认当前产品全部待确认事实（导入一批后免逐条点）。"""
    check_product(product_id, user)
    r = col("brand_facts").update_many(
        live({"product_id": product_id, "confirmed": {"$ne": True}}),
        {"$set": {"confirmed": True}})
    audit("facts_confirmed_all", actor=user, target=product_id,
          detail={"confirmed": r.modified_count})
    return {"ok": True, "confirmed": r.modified_count}


class AskIn(BaseModel):
    question: str
    entity: str | None = None
    product_id: str


@router.post("/ask")
def post_ask(a: AskIn, user: dict = Depends(_READ)) -> dict[str, Any]:
    check_product(a.product_id, user)
    return answer_question(a.question, a.entity, product_id=a.product_id)


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str, user: dict = Depends(_REVIEW)) -> dict:
    """软删文档 + 其块 + 由文档产生的事实（级联软删，可恢复）。"""
    from geo.utils.soft_delete import soft_delete_many
    from geo.utils.trash import DOCUMENT_CASCADE
    check_doc("documents", {"doc_id": doc_id}, user)
    counts = soft_delete_many(["documents", *DOCUMENT_CASCADE],
                              {"doc_id": doc_id}, actor=user,
                              action="delete_document", target=doc_id)
    return {"ok": counts["documents"] > 0, "cascaded": counts}


@router.delete("/{fact_id}")
def delete_fact(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    from geo.utils.soft_delete import soft_delete
    check_doc("brand_facts", {"fact_id": fact_id}, user)
    marked = soft_delete("brand_facts", {"fact_id": fact_id}, actor=user,
                         action="delete_fact", target=fact_id)
    return {"ok": marked > 0}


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