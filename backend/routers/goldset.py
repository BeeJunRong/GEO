"""评测集路由：标注、进度、一致性、成绩。管理员和标注员可用。

标注时只给题目和事实库。机器结果、别人的答案、厂商的判断、题目属于哪一份，都不能出现在这里的返回里。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.evalset import store
from geo.facts.versions import get_version
from geo.utils.soft_delete import audit, live

from ..deps import ADMIN, ANNOTATOR, check_doc, check_product, require_role

router = APIRouter(prefix="/goldset", tags=["goldset"])
_LABEL = require_role(ADMIN, ANNOTATOR)


def _facts(version_id: str | None) -> list[dict[str, Any]] | None:
    """标注时看的事实库；还没有固定版本时返回 None。"""
    if not version_id:
        return None
    return [{"fact_id": f["fact_id"], "fact": f["fact"], "fact_type": f["fact_type"],
             "product_list_complete": bool(f.get("product_list_complete"))} for f in get_version(version_id)["facts"]]


def _question(item: dict[str, Any]) -> dict[str, Any]:
    """盲标能看到的全部内容。加字段前先想清楚会不会露出答案。"""
    return {**{k: item.get(k) for k in ("item_id", "question", "answer", "brand", "brand_match", "facts_version")},
            "facts": _facts(item.get("facts_version"))}


def _item(item_id: str, user: dict) -> dict[str, Any]:
    item = check_doc("gold_items", live({"item_id": item_id}), user)
    if not item:
        raise HTTPException(status_code=404, detail="没有这道题")
    return item


@router.get("/next")
def get_next(product_id: str = Query(...), mode: Literal["new", "repeat"] = "new",
             user: dict = Depends(_LABEL)) -> dict[str, Any]:
    check_product(product_id, user)
    item, why = store.next_item(product_id, user["username"], repeat=mode == "repeat") or (None, None)
    return {"item": item and _question(item), "why": why}


class LabelIn(BaseModel):
    item_id: str
    answer: dict[str, Any] | None = None
    skipped: bool = False
    note: str = ""


@router.post("/labels")
def post_label(b: LabelIn, user: dict = Depends(_LABEL)) -> dict[str, Any]:
    item = _item(b.item_id, user)
    try:
        label = store.save_answer(item, user["username"], b.answer, skipped=b.skipped, note=b.note)
    except store.LabelError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except store.NotYourTurn as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit("gold_label_saved", actor=user, target=b.item_id,
          detail={"label_id": label["label_id"], "kind": label["kind"], "skipped": label["skipped"]})
    return {"ok": True}


@router.get("/progress")
def get_progress(product_id: str = Query(...), user: dict = Depends(_LABEL)) -> dict[str, Any]:
    check_product(product_id, user)
    p = store.progress(product_id, user["username"])
    # 剩下的题要是全有分歧，标注员看到或算出个数，就能猜出眼前这题 AI 不一致
    return p if user["role"] == ADMIN else {**p, "needs_human": None, "by_ai": None}


@router.get("/items")
def get_items(product_id: str = Query(...), user: dict = Depends(_LABEL)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    return store.item_list(product_id, user["username"], user["role"] == ADMIN)


@router.post("/items/{item_id}/open")
def post_open(item_id: str, confirm: bool = False, user: dict = Depends(_LABEL)) -> dict[str, Any]:
    """看一道题的全部标注。封存份的题先提醒，确认后整个问题转到练习份。"""
    item = _item(item_id, user)
    if user["role"] != ADMIN and not store.may_open(item, user["username"]):
        raise HTTPException(status_code=409, detail="这道题你还没标完，先标完再看，免得受别人的答案影响")
    if item["split"] == "sealed" and not confirm:
        return {"need_confirm": True, "same_question": store.same_question(item)}
    moved = store.open_item(item, user)
    return {"need_confirm": False, "moved": moved, "item": _question(item),
            "about": {k: item.get(k) for k in ("engine", "channel", "date", "model", "case_type")},
            "labels": [{k: x.get(k) for k in ("labeler", "kind", "seq", "at", "answer", "skipped", "note")}
                       for x in store.item_labels(item)]}


@router.get("/agreement")
def get_agreement(product_id: str = Query(...), user: dict = Depends(_LABEL)) -> list[dict[str, Any]]:
    """管理员看全部；标注员只看和自己有关的，免得从中猜出没标的题。"""
    check_product(product_id, user)
    me = {"type": "human", "name": user["username"]}
    return [r for r in store.consistency(product_id) if user["role"] == ADMIN or me in (r["a"], r["b"])]


@router.get("/runs")
def get_runs(product_id: str = Query(...), user: dict = Depends(_LABEL)) -> list[dict[str, Any]]:
    """一致率只给管理员：标注员知道一共有几题不一致，就能猜出眼前这题。"""
    check_product(product_id, user)
    runs = store.list_runs(product_id)
    if user["role"] != ADMIN:
        for r in runs:
            r["label_source"].pop("agreement", None)
    return runs
