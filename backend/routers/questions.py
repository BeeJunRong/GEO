"""问句集路由。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from .. import services

router = APIRouter(prefix="/questions", tags=["questions"])


@router.get("")
def get_questions(version: str = Query("formal"), product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    qs = services.list_questions(version)
    return [q for q in qs if q.get("product_id", "p-huawei-phone") == product_id]


@router.post("/seed")
def post_seed() -> dict[str, Any]:
    return services.seed_questions()


class GenIn(BaseModel):
    brand: str = "华为手机"
    competitor: str | None = None
    count: int = 10
    intent_layers: list[str] | None = None
    language: str = "zh"
    product_id: str = "p-huawei-phone"


@router.post("/generate")
def post_generate(g: GenIn) -> dict[str, Any]:
    from geo.questions.ai_gen import generate
    try:
        return generate(brand=g.brand, competitor=g.competitor, count=g.count,
                        intent_layers=g.intent_layers, language=g.language, product_id=g.product_id)
    except Exception as e:  # LLMError/httpx/解析错误统一 502，带明细
        raise HTTPException(status_code=502, detail=str(e)[:300])


class BatchIn(BaseModel):
    version: str = "candidate"
    items: list[str]
    product_id: str = "p-huawei-phone"


@router.post("/batch")
def post_batch(b: BatchIn) -> dict[str, Any]:
    from geo.questions.ai_gen import batch_add
    return batch_add(b.version, b.items, product_id=b.product_id)


class ConfirmIn(BaseModel):
    ids: list[str] | None = None
    version: str = "candidate"


@router.post("/confirm")
def post_confirm(c: ConfirmIn) -> dict[str, Any]:
    from geo.questions.ai_gen import confirm
    return {"confirmed": confirm(ids=c.ids, version=c.version)}


@router.delete("/{question_id}")
def delete_question(question_id: str) -> dict:
    from geo.db import col
    col("questions").delete_one({"question_id": question_id})
    return {"ok": True}