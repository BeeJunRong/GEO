"""问句集路由。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from .. import services
from ..deps import ADMIN, ANNOTATOR, FACT_REVIEWER, OPERATOR, STAFF, check_product, require_role

router = APIRouter(prefix="/questions", tags=["questions"])


@router.get("")
def get_questions(version: str = Query("formal"), product_id: str = "p-huawei-phone",
                  user: dict = Depends(require_role(*STAFF))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    qs = services.list_questions(version)
    return [q for q in qs if q.get("product_id", "p-huawei-phone") == product_id]


BASELINE_PRODUCT = "p-huawei-phone"  # v1.yaml 基线题集（华为手机试点）归属的产品


@router.post("/seed")
def post_seed(user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """导入 data/questions/v1.yaml 基线题集（幂等，直接入 formal/frozen）。仅属基线产品。"""
    check_product(BASELINE_PRODUCT, user)
    return {**services.seed_questions(product_id=BASELINE_PRODUCT), "product_id": BASELINE_PRODUCT}


class GenIn(BaseModel):
    brand: str = "华为手机"
    competitor: str | None = None
    count: int = 10
    intent_layers: list[str] | None = None
    language: str = "zh"
    product_id: str = "p-huawei-phone"


@router.post("/generate")
def post_generate(g: GenIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(g.product_id, user)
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
def post_batch(b: BatchIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(b.product_id, user)
    from geo.questions.ai_gen import batch_add
    return batch_add(b.version, b.items, product_id=b.product_id)


class ConfirmIn(BaseModel):
    ids: list[str] | None = None
    version: str = "candidate"
    product_id: str = "p-huawei-phone"


@router.post("/confirm")
def post_confirm(c: ConfirmIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(c.product_id, user)
    from geo.questions.ai_gen import confirm
    return {"confirmed": confirm(ids=c.ids, version=c.version, product_id=c.product_id)}


class BatchDelIn(BaseModel):
    ids: list[str]
    product_id: str = "p-huawei-phone"


@router.post("/batch_delete")
def post_batch_delete(b: BatchDelIn, user: dict = Depends(require_role(ADMIN))) -> dict:
    """批量软删（产品内限定）。"""
    check_product(b.product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("questions", {"question_id": {"$in": b.ids}, "product_id": b.product_id},
                         actor=user, action="delete_questions", target=f"{len(b.ids)} 题")
    return {"ok": marked > 0, "marked": marked}


@router.delete("/{question_id}")
def delete_question(question_id: str, user: dict = Depends(require_role(ADMIN))) -> dict:
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("questions", {"question_id": question_id}, actor=user,
                         action="delete_question", target=question_id)
    return {"ok": marked > 0}