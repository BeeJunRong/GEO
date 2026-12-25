"""看结果：回答浏览、可见度、竞品。docs/31 §2。"""
from __future__ import annotations

from typing import Any, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.collector.platforms import PLATFORMS
from geo.report import answers, metrics, rivals
from geo.utils.snapshots import finished_rounds

from ..deps import ADMIN, OPERATOR, STAFF, check_doc, check_product, require_role

router = APIRouter(tags=["insights"])


@router.get("/answers")
def get_answers(version: str = "formal", platform: str | None = None, collect_round: int | None = None, question_id: str | None = None,
                show: Literal[answers.SHOW] = "all", text: str = "", page: int = 1, product_id: str = Query(...),
                matrix: bool = False, user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return answers.browse(version, product_id, platform=platform, collect_round=collect_round, question_id=question_id,
                          show=show, text=text.strip(), page=page, matrix=matrix)


@router.get("/answers/{snapshot_id}")
def get_answer(snapshot_id: str, user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    try:
        doc = check_doc("eval_snapshots", {"_id": ObjectId(snapshot_id), "deleted_at": None}, user)
    except InvalidId:
        doc = None
    if not doc:
        raise HTTPException(status_code=404, detail="没有这条回答，可能已经删除")
    return answers.detail(doc)


@router.get("/visibility")
def get_visibility(version: str = "formal", common: bool = False, platform: str | None = None, rounds: list[int] | None = Query(None),
                   product_id: str = Query(...), user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    """common=true 只看各轮共同的、没改过的题；platform 和 rounds 指定比哪几轮。"""
    check_product(product_id, user)
    return metrics.visibility(version, product_id, common=common, platform=platform, rounds=rounds)


def _finished(platform: str, product_id: str, *rounds: int) -> None:
    if platform not in PLATFORMS:
        raise HTTPException(status_code=422, detail="没有这个平台")
    if missing := set(rounds) - set(finished_rounds("formal", platform, product_id)):
        raise HTTPException(status_code=404, detail=f"第 {'、'.join(map(str, sorted(missing)))} 轮不存在，或者还没有采完")


@router.get("/visibility/samples")
def visibility_samples(product_id: str, platform: str, collect_round: int, metric: Literal["mention", "first", "recommend"], common: bool = False,
                       rounds: list[int] | None = Query(None), user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    """一个数是由哪几条回答算出来的。"""
    check_product(product_id, user)
    _finished(platform, product_id, collect_round, *(rounds or []))
    return metrics.samples("formal", product_id, platform, collect_round, metric, common=common, rounds=rounds)


@router.get("/visibility/pair")
def visibility_pair(product_id: str, platform: str, base: int, cur: int, user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    """同一平台的两轮：共同题的提到率、对照题、结论，和引用网站的变化。"""
    check_product(product_id, user)
    _finished(platform, product_id, base, cur)
    return metrics.pair("formal", product_id, platform, base, cur)


@router.get("/rivals")
def get_rivals(version: str = "formal", product_id: str = Query(...),
               user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    check_product(product_id, user)
    return rivals.overview(version, product_id)


class Rival(BaseModel):
    name: str
    aliases: list[str] = []
    domains: list[str] = []


class RivalsIn(BaseModel):
    product_id: str
    domains: list[str] = []  # 我们自己的官网
    rivals: list[Rival] = []


@router.put("/rivals")
def put_rivals(r: RivalsIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(r.product_id, user)
    try:
        return rivals.save(r.product_id, r.domains, [x.model_dump() for x in r.rivals], user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
