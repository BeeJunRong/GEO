"""问句集路由。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from .. import services

router = APIRouter(prefix="/questions", tags=["questions"])


@router.get("")
def get_questions(version: str = Query("v1")) -> list[dict[str, Any]]:
    return services.list_questions(version)


@router.post("/seed")
def post_seed() -> dict[str, Any]:
    return services.seed_questions()


@router.delete("/{question_id}")
def delete_question(question_id: str) -> dict:
    from geo.db import col
    col("questions").delete_one({"question_id": question_id})
    return {"ok": True}