"""知识库(Facts)路由：列表/新增/冲突/裁决 + 文件导入 + 确认 + 文档/块。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from geo.db import col
from geo.evalset.store import outdated_items, use_version
from geo.facts import triples
from geo.facts.store import (DuplicateFact, add_fact, confirm_facts, conflicts, keep_fact, list_facts, mark_conflict,
                             resolve_conflict, update_fact, update_triples)
from geo.facts.versions import create_version, get_version, list_versions
from geo.ingest.store import PAGES, import_document, import_pages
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
        if f.get("conflict_flag"):
            f["conflicts"] = [{k: o[k] for k in ("fact_id", "fact")} for o in conflicts(f)]
        if f.get("confirmed") is not False:
            f.setdefault("triples", triples.split(f))  # 早期的事实到下次打分时才存
        f["due"] = triples.due(f)
    return fs


@router.post("")
def post_fact(f: FactIn, product_id: str = Query(...),
              user: dict = Depends(_WRITE)) -> dict[str, Any]:
    ent, pid = _resolve_entity(f.entity, product_id, user)
    try:
        d = add_fact(ent, f.fact, f.fact_type, f.source_url, input_mode=f.input_mode, product_id=pid)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not d.get("reused"):  # 以前录过的，不能记成这个人加的
        audit("fact_added", actor=user, target=d["fact_id"], detail={"product_id": pid})
    d["_id"] = str(d["_id"])
    return d


class FactEdit(BaseModel):
    fact: str | None = None
    fact_type: str | None = None
    source_url: str | None = None
    products: list[str] | None = None
    product_list_complete: bool | None = None


class TriplesEdit(BaseModel):
    triples: list[dict[str, Any]] | None  # None：不要人工改的，按原文重新拆


def _found(doc: dict | None) -> dict:
    if not doc:
        raise HTTPException(status_code=404, detail="没有这条数据，可能已经删除")
    return doc


@router.put("/{fact_id}")
def put_fact(fact_id: str, f: FactEdit, user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    """改内容，旧内容留在修改记录里。labels_to_review：评测集里有几题的答案引用了改过的事实。"""
    _found(check_doc("brand_facts", live({"fact_id": fact_id}), user))
    try:
        doc = update_fact(fact_id, f.model_dump(exclude_unset=True), user)
    except DuplicateFact as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _edited(doc)


@router.put("/{fact_id}/triples")
def put_triples(fact_id: str, t: TriplesEdit, user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    _found(check_doc("brand_facts", live({"fact_id": fact_id}), user))
    try:
        return _edited(update_triples(fact_id, t.triples, user))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _edited(doc: dict[str, Any]) -> dict[str, Any]:
    return {**doc, "_id": str(doc["_id"]), "labels_to_review": len(outdated_items(doc.get("product_id") or BASELINE_PRODUCT_ID))}


@router.post("/{fact_id}/review")
def post_review(fact_id: str, user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    """已审，保留。"""
    _found(check_doc("brand_facts", live({"fact_id": fact_id}), user))
    doc = keep_fact(fact_id, user)
    return {**doc, "_id": str(doc["_id"])}


@router.get("/{fact_id}/history")
def get_history(fact_id: str, user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    _found(check_doc("brand_facts", {"fact_id": fact_id}, user))
    return list(col("fact_history").find(live({"fact_id": fact_id}), {"_id": 0}).sort([("at", -1), ("_id", -1)]))


@router.post("/versions")
def post_version(product_id: str = Query(...), user: dict = Depends(_REVIEW)) -> dict[str, Any]:
    """把现在的事实存成一个固定版本，评测集的标注和考试改用这一版。"""
    check_product(product_id, user)
    try:
        version = create_version(product_id, user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**version, "goldset_items": use_version(product_id, version["version_id"])}


@router.get("/versions")
def get_versions(product_id: str = Query(...), user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    return list_versions(product_id)


@router.get("/versions/{version_id}")
def get_one_version(version_id: str, user: dict = Depends(_READ)) -> dict[str, Any]:
    _found(check_doc("fact_versions", live({"version_id": version_id}), user))
    return get_version(version_id)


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
        res = import_document(tmp_path, entity=ent, product_id=pid, filename=file.filename)
        if not res["reused"]:  # 以前导入过的，不能记成这个人导入的
            audit("document_imported", actor=user, target=file.filename,
                  detail={"entity": ent, "product_id": pid,
                          "candidate_facts": res["candidate_facts"], "chunks": res["chunks"]})
        return res
    finally:
        os.unlink(tmp_path)


class PagesIn(BaseModel):
    product_id: str
    urls: list[str]


@router.post("/import/url")
def post_import_url(b: PagesIn, user: dict = Depends(_WRITE)) -> dict[str, Any]:
    """读几个网页，每个单独说结果。"""
    check_product(b.product_id, user)
    urls = list(dict.fromkeys(u.strip() for u in b.urls if u.strip()))
    if not 1 <= len(urls) <= PAGES:
        raise HTTPException(status_code=422, detail=f"一次填 1 到 {PAGES} 个网址，一行一个")
    return {"rows": import_pages(urls, product_id=b.product_id, user=user)}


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
    _found(check_doc("brand_facts", live({"fact_id": fact_id}), user))
    mark_conflict(fact_id)
    audit("fact_conflict_marked", actor=user, target=fact_id)
    return {"ok": True}


@router.post("/resolve")
def post_resolve(fact_id: str, keep_id: str, user: dict = Depends(_REVIEW)) -> dict:
    if fact_id == keep_id:
        raise HTTPException(422, "要选两条不同的事实")
    for fid in (fact_id, keep_id):  # 要留的那条已经删了还裁决，两条就都不能用了
        _found(check_doc("brand_facts", live({"fact_id": fid}), user))
    resolve_conflict(fact_id, keep_id)
    audit("fact_conflict_resolved", actor=user, target=fact_id, detail={"keep_id": keep_id})
    return {"ok": True}


@router.post("/{fact_id}/confirm")
def post_confirm(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    doc = _found(check_doc("brand_facts", live({"fact_id": fact_id}), user))
    confirm_facts(doc.get("product_id"), [doc])
    audit("fact_confirmed", actor=user, target=fact_id)
    return {"ok": True}


@router.post("/confirm_all")
def post_confirm_all(product_id: str = Query(...),
                     user: dict = Depends(_REVIEW)) -> dict:
    """批量确认当前产品全部待确认事实（导入一批后免逐条点）。"""
    check_product(product_id, user)
    done = confirm_facts(product_id, list(col("brand_facts").find(live({"product_id": product_id, "confirmed": {"$ne": True}}))))
    audit("facts_confirmed_all", actor=user, target=product_id,
          detail={"confirmed": done})
    return {"ok": True, "confirmed": done}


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
    _found(check_doc("documents", live({"doc_id": doc_id}), user))  # 删过的再删，会带走后来单独恢复的事实
    counts = soft_delete_many(["documents", *DOCUMENT_CASCADE],
                              {"doc_id": doc_id}, actor=user,
                              action="delete_document", target=doc_id)
    return {"ok": counts["documents"] > 0, "cascaded": counts}


@router.delete("/{fact_id}")
def delete_fact(fact_id: str, user: dict = Depends(_REVIEW)) -> dict:
    from geo.utils.soft_delete import soft_delete
    _found(check_doc("brand_facts", live({"fact_id": fact_id}), user))
    marked = soft_delete("brand_facts", {"fact_id": fact_id}, actor=user,
                         action="delete_fact", target=fact_id)
    return {"ok": marked > 0}


@router.post("/ask/stream")
def post_ask_stream(a: AskIn, user: dict = Depends(_READ)):
    check_product(a.product_id, user)
    import json as _json
    from fastapi.responses import StreamingResponse
    from geo.config import get_settings
    from geo.llm import usage
    from geo.llm.client import stream_chat
    from geo.rag.qa import QA_SYSTEM_TEXT, _build_user, recall

    def gen():
        hits, sources, extractive = recall(a.question, product_id=a.product_id)
        yield f"event: sources\ndata: {_json.dumps(sources, ensure_ascii=False)}\n\n"
        if get_settings().qa_mode == "generative" and hits:
            try:
                with usage.about("ask", a.product_id):
                    chunks = stream_chat(QA_SYSTEM_TEXT, _build_user(a.question, hits))
                for chunk in chunks:
                    yield f"event: delta\ndata: {_json.dumps(chunk, ensure_ascii=False)}\n\n"
            except Exception:  # LLMError/httpx 传输错误均回退抽取式，避免流式 500
                yield f"event: delta\ndata: {_json.dumps(extractive, ensure_ascii=False)}\n\n"
        else:
            yield f"event: delta\ndata: {_json.dumps(extractive, ensure_ascii=False)}\n\n"
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")