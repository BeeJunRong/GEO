"""采集路由：远程输入 + 进度（读库计数）。发起采集走 /runs，先预估再确认。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from geo.collector.platforms import channel_of
from geo.db import col
from geo.utils.snapshots import latest_round, round_filter
from geo.utils.soft_delete import audit

from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(prefix="/collect", tags=["collect"])


class AssistIn(BaseModel):
    text: str = ""
    keys: list[str] = []


@router.post("/assist")
def post_assist(b: AssistIn, user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """远程输入（noVNC 键盘不可用的替代）：入队，采集在登录/校验等待循环里送入页面。"""
    from geo.collector.assist import push_key, push_text
    if b.text:
        push_text(b.text)
    for k in b.keys:
        push_key(k)
    queued = {"queued": (1 if b.text else 0) + len(b.keys)}
    audit("collect_assist_input", actor=user, detail=queued)  # 内容可能是手机号和验证码，只记条数
    return queued


@router.get("/status")
def get_status(version: str = "formal", collect_round: int | None = None,
               product_id: str = Query(...),
               user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    from geo.utils.soft_delete import live
    collect_round = collect_round or latest_round(version, "doubao", product_id) or 1
    total = col("questions").count_documents(live({"question_set_version": version, "frozen": True,
                                                    "product_id": product_id}))
    done = len(col("eval_snapshots").distinct("question_id", live({  # 已有回答的问句数，重复提问不多算
        "question_set_version": version, "platform": "doubao",
        "collect_round": round_filter(collect_round),
        "collect_path": channel_of("doubao"), "is_sample": {"$ne": True}, "product_id": product_id,
    })))
    return {"version": version, "round": collect_round, "total": total, "done": done,
            "progress": round(done / total, 3) if total else 0}