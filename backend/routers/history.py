"""操作日志：谁在什么时候做了什么。只有管理员能看，只能看不能改。docs/31 §4.3。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from geo.db import col
from geo.jobs.quota import BEIJING
from geo.utils.audit_names import GROUPS, name_of

from ..deps import ADMIN, require_role

router = APIRouter(prefix="/audit", tags=["audit"])
PAGE = 50


@router.get("")
def get_audit(user_name: str = "", group: str = "", since: date | None = None, until: date | None = None, page: int = Query(1, ge=1, le=1000),
              user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    query: dict[str, Any] = {}
    if user_name:
        query |= {"actor": None} if user_name == "系统" else {"actor.username": user_name}
    if group:
        if group not in GROUPS:
            raise HTTPException(status_code=422, detail="没有这一类")
        query["action"] = {"$in": list(GROUPS[group])}
    if since or until:
        def at(d: date) -> datetime:
            return datetime.combine(d, time(), BEIJING).astimezone(timezone.utc)
        query["ts"] = {**({"$gte": at(since)} if since else {}), **({"$lt": at(until + timedelta(days=1))} if until else {})}
    found = list(col("audit_logs").find(query, {"_id": 0}).sort("ts", -1).skip((page - 1) * PAGE).limit(PAGE + 1))
    people = sorted({u["username"] for u in col("users").find({}, {"username": 1})})
    return {"groups": list(GROUPS), "people": people, "more": len(found) > PAGE,
            "rows": [{"at": str(r["ts"]), "who": (r.get("actor") or {}).get("username") or "系统", "what": name_of(r["action"]), "target": r.get("target"),
                      "detail": {k: str(v)[:300] for k, v in (r.get("detail") or {}).items()}} for r in found[:PAGE]]}
