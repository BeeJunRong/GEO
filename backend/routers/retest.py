"""复测/对比路由：触发复测 + 标对照题 + 对比列表。客户只能看到审核通过的对比。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.collector.platforms import platform_label
from geo.db import col
from geo.report.effect import published, set_questions
from geo.report.review import APPROVED
from geo.utils.product_match import own
from geo.utils.snapshots import is_core
from geo.utils.soft_delete import audit, live

from .. import services
from ..deps import ADMIN, CLIENT, OPERATOR, check_doc, check_product, require_role
from .reports import ReviewIn, apply_review

router = APIRouter(tags=["retest"])


@router.post("/retest")
def post_retest(version: str = "formal", platform: str = "doubao",
                baseline: str = "previous", product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """给最近采完的两轮补打分，再对比。只排队，马上返回任务；进度看 /runs/current。这个平台已经有一个在打分时返回 409。"""
    check_product(product_id, user)
    try:
        res = services.start_retest(version, platform, baseline, user=user, product_id=product_id)
    except ValueError as exc:  # 没有数据、平台代号不对：告诉操作的人原因
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit("create_comparison", actor=user, target=res["job_id"], detail={"platform": platform, "baseline": baseline})
    return res


class ControlsIn(BaseModel):
    product_id: str
    version: str = "formal"
    question_ids: list[str]


@router.put("/retest/controls")
def put_controls(c: ControlsIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """设定对照题，整份替换。"""
    check_product(c.product_id, user)
    scope = live({"product_id": c.product_id, "question_set_version": c.version})
    usable = {q["question_id"] for q in col("questions").find(scope) if is_core(q)}
    if bad := [i for i in c.question_ids if i not in usable]:
        raise HTTPException(status_code=422, detail=f"有 {len(bad)} 个问题不能当对照题：只能选不含品牌名的自然原题")
    col("questions").update_many(scope, {"$set": {"is_control": False}})
    col("questions").update_many({**scope, "question_id": {"$in": c.question_ids}}, {"$set": {"is_control": True}})
    audit("set_control_questions", actor=user, target=c.product_id, detail={"question_ids": c.question_ids})
    return {"controls": len(set(c.question_ids))}


@router.get("/retest/published")
def get_published(version: str = "formal", product_id: str = Query(...),
                  user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """发出去的内容：有没有被引用，对应的问题提到率怎么变。"""
    check_product(product_id, user)
    return published(version, product_id=product_id)


class QuestionsIn(BaseModel):
    question_ids: list[str]


@router.put("/retest/published/{record_id}/questions")
def put_published_questions(record_id: str, b: QuestionsIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    rec = check_doc("publish_records", live({"record_id": record_id}), user)
    if not rec:
        raise HTTPException(status_code=404, detail="没有这条投放登记，或者已经删除")
    try:
        return {"question_ids": set_questions(rec, b.question_ids, user)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _for_client(c: dict[str, Any]) -> dict[str, Any]:
    """客户版只有提及率和结论，不带总分、位次等内部数字。"""
    def rate(g: dict[str, Any]) -> dict[str, Any]:
        return {k: g[k] for k in ("k", "n", "ci")}
    ctl = c["control"]
    return {**{k: c[k] for k in ("comparison_id", "platform", "base_round", "cur_round", "conclusion")},
            "platform_label": platform_label(c["platform"]), "created_at": c["created_at"],
            "base": rate(c["base"]), "cur": rate(c["cur"]), "common_questions": c.get("common_questions"), "source_note": c.get("source_note"),
            "control": ctl and {"base": rate(ctl["base"]), "cur": rate(ctl["cur"])}}


@router.get("/comparisons")
def get_comparisons(product_id: str = Query(...),
                    user: dict = Depends(require_role(ADMIN, OPERATOR, CLIENT))) -> list[dict[str, Any]]:
    check_product(product_id, user)
    if user["role"] == CLIENT:
        return [_for_client(c) for c in col("retest_comparisons").find(
            live({"product_id": product_id, **APPROVED})).sort("created_at", -1)]
    cs = list(col("retest_comparisons").find(live({"product_id": own(product_id)})).sort("created_at", -1))
    for c in cs:
        c["_id"] = str(c["_id"])
        c["platform_label"] = platform_label(c.get("platform") or "")
    return cs


@router.post("/comparisons/{comparison_id}/review")
def post_review(comparison_id: str, r: ReviewIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    return apply_review("retest_comparisons", {"comparison_id": comparison_id}, r, user, "review_comparison")


@router.delete("/retest/{comparison_id}")
def delete_comparison(comparison_id: str, user: dict = Depends(require_role(ADMIN))) -> dict:
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("retest_comparisons", {"comparison_id": comparison_id},
                         actor=user, action="delete_comparison", target=comparison_id)
    return {"ok": marked > 0}