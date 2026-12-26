"""写稿要求：改一版、试写、用上或换回来。docs/08 §3.7。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo.content import recipes
from geo.utils.soft_delete import live

from ..deps import ADMIN, EDITOR, OPERATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/recipes", tags=["recipes"])
_WRITE = require_role(ADMIN, OPERATOR, EDITOR)
Fmt = Literal["qa", "compare", "product", "social"]


class RecipeIn(BaseModel):
    product_id: str
    format: Fmt
    plan: str = Field(max_length=2000)
    write: str = Field(max_length=5000)
    note: str = Field("", max_length=200)


class UseIn(BaseModel):
    product_id: str
    format: Fmt
    recipe_id: str | None = None  # 不填就是换回系统自带的


class TrialIn(BaseModel):
    question_id: str


@router.get("")
def get_recipes(product_id: str = Query(...), user: dict = Depends(_WRITE)) -> dict[str, Any]:
    check_product(product_id, user)
    return recipes.board(product_id)


@router.post("")
def post_recipe(b: RecipeIn, user: dict = Depends(_WRITE)) -> dict[str, Any]:
    check_product(b.product_id, user)
    return {"recipe_id": recipes.save(b.product_id, b.format, b.plan, b.write, b.note, user)["recipe_id"]}


@router.put("/use")
def put_use(b: UseIn, user: dict = Depends(_WRITE)) -> dict[str, bool]:
    check_product(b.product_id, user)
    recipes.use(b.product_id, b.format, b.recipe_id, user)
    return {"ok": True}


@router.post("/{recipe_id}/try")
def post_try(recipe_id: str, b: TrialIn, user: dict = Depends(_WRITE)) -> dict[str, bool]:
    if not (r := check_doc("writing_recipes", live({"recipe_id": recipe_id}), user)):
        raise HTTPException(status_code=404, detail="没有这一版")
    recipes.ask_trial(r, b.question_id, user)
    return {"ok": True}
