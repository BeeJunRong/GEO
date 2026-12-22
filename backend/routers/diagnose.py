"""缺口诊断路由：触发诊断 + 缺口列表 + 查没被引用的原因。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from geo.db import col
from geo.content.patch import ADVICE, TEXT_REASONS
from geo.diagnosis.cause import cause_view, check_gap
from geo.diagnosis.engine import diagnose
from geo.utils.product_match import product_name
from geo.runs.trace import finish_diagnose_run, format_exc, start_diagnose_run
from geo.utils.soft_delete import audit, live

from ..deps import ADMIN, EDITOR, OPERATOR, check_doc, check_product, require_role

router = APIRouter(tags=["diagnose"])

_READ = require_role(ADMIN, OPERATOR, EDITOR)  # 编辑从缺口生成内容，要能看


def _cause(gap: dict[str, Any]) -> dict[str, Any]:
    c = cause_view(gap)
    return {**c, "advice": ADVICE[c["reason"]], "patchable": c["reason"] in TEXT_REASONS}


@router.post("/diagnose")
def post_diagnose(version: str = "formal", platform: str = "doubao", entity: str = "",
                  product_id: str = Query(...),
                  user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    entity = entity or product_name(product_id)  # B3：实体默认取产品名（产品即品牌）
    run = start_diagnose_run(product_id, version, platform, entity)
    try:
        result = diagnose(version, platform, entity, product_id=product_id,
                          diagnose_run_id=run["diagnose_run_id"],
                          diagnose_number=run["diagnose_number"])
    except Exception as exc:  # noqa: BLE001
        finish_diagnose_run(run["diagnose_run_id"], {}, error=format_exc(exc))
        raise
    finish_diagnose_run(run["diagnose_run_id"], result)
    return {"diagnose_run_id": run["diagnose_run_id"], "diagnose_number": run["diagnose_number"],
            **result}


@router.get("/gaps/rounds")
def get_gap_rounds(version: str = "formal", platform: str = "doubao",
                   product_id: str = Query(...),
                   user: dict = Depends(require_role(ADMIN, OPERATOR))) -> list[dict[str, Any]]:
    """诊断轮次列表（第几轮/时间/缺口数），新→旧。"""
    check_product(product_id, user)
    pipe = list(col("gap_reports").aggregate([
        {"$match": live({"question_set_version": version, "platform": platform,
                         "product_id": product_id})},
        {"$group": {"_id": {"n": "$diagnose_number", "r": "$diagnose_run_id"},
                    "gaps": {"$sum": 1}, "created_at": {"$min": "$created_at"}}},
        {"$sort": {"_id.n": -1, "created_at": -1}},
    ]))
    return [{"diagnose_number": d["_id"].get("n"), "diagnose_run_id": d["_id"].get("r"),
             "gaps": d["gaps"], "created_at": d["created_at"]} for d in pipe]


@router.get("/gaps")
def get_gaps(version: str = "formal", platform: str = "doubao", round: int | None = None,
             product_id: str = Query(...),
             user: dict = Depends(_READ)) -> list[dict[str, Any]]:
    """缺口列表；round=第几轮诊断（缺省=最新轮）。带问句原文便于展示。"""
    check_product(product_id, user)
    q: dict[str, Any] = {"question_set_version": version, "platform": platform,
                         "product_id": product_id}
    if round is None:
        latest = col("gap_reports").find_one(live(q), sort=[("diagnose_number", -1),
                                                            ("created_at", -1)])
        if latest is not None:
            q["diagnose_number"] = latest.get("diagnose_number")
    else:
        q["diagnose_number"] = round
    gs = list(col("gap_reports").find(live(q), {"own_page": 0}))  # 页面正文太长，列表不带
    qtexts = {d["question_id"]: d.get("text", "")
              for d in col("questions").find({"question_id": {"$in": [g.get("question_id") for g in gs]}})}
    for g in gs:
        g["_id"] = str(g["_id"])
        if g.get("snapshot_id") is not None:
            g["snapshot_id"] = str(g["snapshot_id"])
        g["question_text"] = qtexts.get(g.get("question_id"), "")
        g["cause"] = _cause(g)
    return gs


class CauseIn(BaseModel):
    own_url: str = ""


@router.post("/gaps/{report_id}/cause")
def post_gap_cause(report_id: str, c: CauseIn,
                   user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """拿自己的页面和这一轮被引用的页面对比，查没被引用的原因。要抓网页和调模型，最长一分多钟。"""
    gap = check_doc("gap_reports", live({"report_id": report_id}), user)
    if not gap:
        raise HTTPException(status_code=404, detail="缺口不存在")
    cause = check_gap(gap, c.own_url)
    audit("gap_cause_checked", actor=user, target=report_id,
          detail={"own_url": c.own_url, "stage": cause["stage"], "reason": cause["reason"]})
    return _cause({"cause": cause})


@router.get("/gaps/{report_id}/detail")
def get_gap_detail(report_id: str, user: dict = Depends(_READ)) -> dict[str, Any]:
    """诊断详情：完整问题 + 大模型回复全文 + 截图（有则给 URL）+ 证据上下文。"""
    g = col("gap_reports").find_one({"report_id": report_id})
    if not g:
        raise HTTPException(status_code=404, detail="缺口不存在")
    check_product(g.get("product_id", ""), user)
    q = col("questions").find_one({"question_id": g.get("question_id")}) or {}
    snap = None
    if g.get("snapshot_id") is not None:
        from bson import ObjectId
        snap = col("eval_snapshots").find_one({"_id": ObjectId(str(g["snapshot_id"]))})
    out = {k: g[k] for k in ("report_id", "question_id", "gap_type", "severity", "evidence",
                             "diagnose_number", "diagnose_run_id", "created_at") if k in g}
    out["cause"], out["own_url"] = _cause(g), g.get("own_url") or ""
    if g.get("snapshot_id") is not None:
        out["snapshot_id"] = str(g["snapshot_id"])
    out["question"] = {"question_id": q.get("question_id"), "text": q.get("text", ""),
                       "intent_layer": q.get("intent_layer")}
    if snap:
        has_shot = bool(snap.get("screenshot_path"))
        out["snapshot"] = {"raw_answer_full": snap.get("raw_answer_full", ""),
                           "collected_at": snap.get("collected_at"),
                           "collect_round": snap.get("collect_round"),
                           "platform": snap.get("platform"),
                           "mentions_brand": snap.get("mentions_brand"),
                           "brand_rank": snap.get("brand_rank"),
                           "recommend": snap.get("recommend"),
                           "recommend_method": snap.get("recommend_method"),
                           "screenshot_url": (f"/gaps/{report_id}/screenshot" if has_shot else None)}
    else:
        out["snapshot"] = None
    return out


@router.get("/gaps/{report_id}/screenshot")
def get_gap_screenshot(report_id: str, user: dict = Depends(_READ)):
    """出图：仅限 artifacts/screenshots 下的文件（防穿越）。"""
    from fastapi.responses import FileResponse
    from geo.collector.doubao import SCREENSHOT_DIR
    g = col("gap_reports").find_one({"report_id": report_id})
    if not g or g.get("snapshot_id") is None:
        raise HTTPException(status_code=404, detail="缺口或快照不存在")
    check_product(g.get("product_id", ""), user)
    from bson import ObjectId
    snap = col("eval_snapshots").find_one({"_id": ObjectId(str(g["snapshot_id"]))})
    sp = (snap or {}).get("screenshot_path")
    if not sp:
        raise HTTPException(status_code=404, detail="该快照无截图")
    path = Path(sp).resolve()
    if not path.is_file() or not path.is_relative_to(SCREENSHOT_DIR.resolve()):
        raise HTTPException(status_code=404, detail="截图文件不存在")
    return FileResponse(str(path), media_type="image/png")