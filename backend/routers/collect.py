"""采集路由：Web 触发（异步 spawn，弹浏览器+无TTY登录）+ 进度（读库计数）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from geo.collector.doubao import DEFAULT_REPEATS
from geo.db import col
from geo.utils.snapshots import latest_round, next_round, round_filter

from ..deps import ADMIN, OPERATOR, check_product, require_role

router = APIRouter(prefix="/collect", tags=["collect"])
ROOT = Path(__file__).resolve().parents[2]


@router.post("")
def post_collect(version: str = "formal", collect_round: int | None = None, scope: str = "standard",
                 repeats: int = Query(DEFAULT_REPEATS, ge=1, le=10),
                 product_id: str = Query(...),
                 user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    check_product(product_id, user)
    collect_round = collect_round or next_round(version, "doubao", product_id)
    script = ROOT / "scripts" / "run_collect_web.py"
    subprocess.Popen(
        [sys.executable, str(script), "--version", version, "--round", str(collect_round),
         "--scope", scope, "--product", product_id, "--repeats", str(repeats)],
        cwd=str(ROOT),
    )
    return {"started": True, "version": version, "round": collect_round, "scope": scope,
            "repeats": repeats, "product_id": product_id}


class AssistIn(BaseModel):
    text: str = ""
    keys: list[str] = []


@router.post("/assist")
def post_assist(b: AssistIn, product_id: str = Query(...),
                user: dict = Depends(require_role(ADMIN, OPERATOR))) -> dict[str, Any]:
    """远程输入必须按当前产品授权，避免一个产品的操作影响另一个产品的采集。"""
    check_product(product_id, user)
    from geo.collector.assist import push_key, push_text
    if b.text:
        push_text(b.text)
    for k in b.keys:
        push_key(k)
    return {"queued": (1 if b.text else 0) + len(b.keys), "product_id": product_id}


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
        "collect_path": "c_web", "is_sample": {"$ne": True}, "product_id": product_id,
    })))
    return {"version": version, "round": collect_round, "total": total, "done": done,
            "progress": round(done / total, 3) if total else 0}