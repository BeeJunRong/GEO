"""问句集路由。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.utils.product_match import BASELINE_PRODUCT_ID, own
from geo.utils.soft_delete import audit

from .. import services
from ..deps import ADMIN, ANNOTATOR, FACT_REVIEWER, OPERATOR, STAFF, check_product, require_role

router = APIRouter(prefix="/questions", tags=["questions"])


@router.get("")
def get_questions(version: str = Query("formal"), product_id: str = Query(...),
                  user: dict = Depends(require_role(*STAFF))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    qs = services.list_questions(version)
    return [q for q in qs if (q.get("product_id") or BASELINE_PRODUCT_ID) == product_id]


@router.post("/seed")
def post_seed(user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """导入 data/questions/v1.yaml 基线题集（幂等，直接入 formal/frozen）。仅属基线产品。"""
    check_product(BASELINE_PRODUCT_ID, user)
    res = services.seed_questions()
    audit("seed_questions", actor=user, target=BASELINE_PRODUCT_ID, detail={k: res[k] for k in ("inserted", "updated")})
    return {**res, "product_id": BASELINE_PRODUCT_ID}


class QuestionOptions(BaseModel):
    strategy: Literal["natural", "scenario", "structured"] = "natural"
    is_fixed: bool = False


class GenIn(QuestionOptions):
    brand: str | None = None
    competitor: str | None = None
    audience: str | None = Field(None, max_length=200)
    scene: str | None = Field(None, max_length=200)
    count: int = Field(10, ge=1, le=30)  # 再多，模型一次写不完会超时
    intent_layers: list[str] | None = None
    language: str = "zh"
    product_id: str


@router.post("/generate")
def post_generate(g: GenIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """AI 生成基准问句：输入的品牌写法自动匹配库中真实产品（名称/别名），匹配不到则 422。"""
    from geo.db import col
    from geo.questions.ai_gen import NoCategory, generate, match_product
    check_product(g.product_id, user)
    pid = g.product_id
    matched = None
    if g.brand and g.brand.strip():
        matched = match_product(g.brand)
        if not matched:
            raise HTTPException(status_code=422, detail=(
                f"品牌「{g.brand}」未匹配到真实产品：请先在左侧新建产品，或使用已有产品的名称/别名"))
        if matched["product_id"] != g.product_id:
            raise HTTPException(status_code=422, detail="品牌不属于当前产品，请先切换到对应产品")
    try:
        res = generate(brand=(g.brand or "").strip() or None, competitor=g.competitor, count=g.count,
                       intent_layers=g.intent_layers, language=g.language, audience=(g.audience or "").strip() or None,
                       scene=(g.scene or "").strip() or None, product_id=pid, strategy=g.strategy, is_fixed=g.is_fixed)
    except NoCategory as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:  # LLMError/httpx/解析错误统一 502，带明细
        raise HTTPException(status_code=502, detail=str(e)[:300])
    audit("generate_questions", actor=user, target=pid, detail={k: res[k] for k in ("asked", "added", "missing", "skipped")})
    prod = matched or col("products").find_one({"product_id": pid}) or {}
    res["matched_product"] = {"product_id": pid, "name": prod.get("name")}
    return res


class BatchIn(QuestionOptions):
    version: str = "candidate"
    items: list[str]
    product_id: str


@router.post("/batch")
def post_batch(b: BatchIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(b.product_id, user)
    from geo.questions.ai_gen import batch_add
    res = batch_add(b.version, b.items, product_id=b.product_id, strategy=b.strategy, is_fixed=b.is_fixed)
    audit("add_questions", actor=user, target=b.product_id, detail=res)
    return res


class LayerIn(BaseModel):
    product_id: str
    layer: str


@router.put("/{question_id}/layer")
def put_layer(question_id: str, b: LayerIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """人工改意图层。标准库里的题也能改，题目原文不变（docs/03 §4）。"""
    check_product(b.product_id, user)
    from geo.questions.ai_gen import set_layer
    try:
        return set_layer(question_id, b.layer, user, product_id=b.product_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="题目不存在或已删除")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


class ConfirmIn(BaseModel):
    ids: list[str] | None = None
    version: str = "candidate"
    product_id: str


@router.post("/confirm")
def post_confirm(c: ConfirmIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(c.product_id, user)
    from geo.questions.ai_gen import confirm
    done = {"confirmed": confirm(ids=c.ids, version=c.version, product_id=c.product_id)}
    audit("confirm_questions", actor=user, target=c.product_id, detail=done)
    return done


class BatchDelIn(BaseModel):
    ids: list[str]
    product_id: str


@router.post("/batch_delete")
def post_batch_delete(b: BatchDelIn, user: dict = Depends(require_role(ADMIN))) -> dict:
    """批量软删（产品内限定）。"""
    check_product(b.product_id, user)
    from geo.utils.soft_delete import soft_delete
    scope: dict[str, Any] = {"product_id": b.product_id}
    if b.product_id == BASELINE_PRODUCT_ID:
        scope = {"$or": [{"product_id": b.product_id}, {"product_id": None}]}
    marked = soft_delete("questions", {"question_id": {"$in": b.ids}, **scope},
                         actor=user, action="delete_questions", target=f"{len(b.ids)} 题")
    return {"ok": marked > 0, "marked": marked}


@router.delete("/{question_id}")
def delete_question(question_id: str, user: dict = Depends(require_role(ADMIN))) -> dict:
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("questions", {"question_id": question_id}, actor=user,
                         action="delete_question", target=question_id)
    return {"ok": marked > 0}


class FixedIn(BaseModel):
    product_id: str
    ids: list[str] = Field(min_length=1, max_length=500)
    is_fixed: bool


@router.put("/fixed")
def set_fixed(b: FixedIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, int]:
    from geo.db import col
    from geo.utils.soft_delete import live
    check_product(b.product_id, user)
    n = col("questions").update_many(live({"product_id": own(b.product_id), "question_id": {"$in": b.ids}}),
                                     {"$set": {"is_fixed": b.is_fixed}}).matched_count
    audit("questions_fixed", actor=user, target=b.product_id, detail={"is_fixed": b.is_fixed, "questions": n})
    return {"updated": n}


class GroupIn(BaseModel):
    product_id: str
    ids: list[str] = Field(min_length=1, max_length=500)
    group: str = Field("", max_length=20)


@router.post("/group")
def post_group(b: GroupIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, int]:
    """给一批题归组，group 空着是取消归组。docs/31 §6.3。"""
    check_product(b.product_id, user)
    from geo.questions.ai_gen import set_group
    return {"grouped": set_group(b.ids, b.group.strip(), user, product_id=b.product_id)}


# ---- 行业模板 ----
@router.get("/templates")
def get_templates(user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, str]]:
    from geo.questions import templates
    return templates.listing()


@router.get("/templates/{key}")
def get_template(key: str, product_id: str = Query(...), user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """换上这个品牌的品类和名字以后是什么样。"""
    check_product(product_id, user)
    return _template("preview", product_id, key)


class TemplateIn(BaseModel):
    product_id: str
    questions: list[str] = Field(max_length=100)
    avoid: bool = False
    asks: bool = False


@router.post("/templates/{key}")
def post_template(key: str, b: TemplateIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """套用：题目进备选库；要的话，不能写的词和要补的资料也一起加。"""
    check_product(b.product_id, user)
    return _template("apply", b.product_id, key, b.questions, avoid=b.avoid, asks=b.asks, user=user)


def _template(what: str, *args: Any, **kw: Any) -> dict[str, Any]:
    from geo.questions import templates
    try:
        return getattr(templates, what)(*args, **kw)
    except KeyError as e:
        raise HTTPException(status_code=404, detail="没有这个模板") from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
