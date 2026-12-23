"""分享链接：不用登录就能看一份已经审核通过的报告，到期、撤回或收回后马上打不开。docs/31 §4.2。

库里只存链接里那串随机字符的哈希，所以链接只在建好的时候给一次，丢了就重新建一条。
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live
from . import generator
from .review import CLIENT_REPORT, ReviewConflict

DAYS = (7, 30, 90)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def create(report: dict[str, Any], days: int, user: dict[str, Any]) -> dict[str, Any]:
    if not col("report_runs").find_one(live({"run_id": report["run_id"], **CLIENT_REPORT})):
        raise ReviewConflict("只有审核通过、客户能看的报告才能分享")
    now, token = datetime.now(timezone.utc), secrets.token_urlsafe(32)
    doc = {"share_id": f"sh-{uuid.uuid4().hex[:10]}", "token_hash": _hash(token), "run_id": report["run_id"], "product_id": report["product_id"],
           "created_by": user["username"], "created_at": now, "expires_at": now + timedelta(days=days), "revoked_at": None, "views": 0, "last_view_at": None}
    col("report_shares").insert_one(doc)
    audit("share_created", actor=user, target=report["run_id"], detail={"share_id": doc["share_id"], "days": days})
    return {"share_id": doc["share_id"], "token": token, "expires_at": str(doc["expires_at"])}


def listing(run_id: str) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    return [{"share_id": s["share_id"], "created_by": s["created_by"], "created_at": str(s["created_at"]), "expires_at": str(s["expires_at"]), "views": s["views"],
             "last_view_at": str(s["last_view_at"]) if s["last_view_at"] else None,
             "state": "revoked" if s["revoked_at"] else "expired" if _utc(s["expires_at"]) <= now else "open"}
            for s in col("report_shares").find({"run_id": run_id}).sort("created_at", -1)]


def revoke(share_id: str, user: dict[str, Any]) -> None:
    col("report_shares").update_one({"share_id": share_id, "revoked_at": None}, {"$set": {"revoked_at": datetime.now(timezone.utc)}})
    audit("share_revoked", actor=user, target=share_id)


def open_page(token: str) -> str | None:
    """打开一次。每次都重新看报告还在不在、有没有撤回；看不了一律返回 None，不说原因。"""
    now = datetime.now(timezone.utc)
    s = col("report_shares").find_one({"token_hash": _hash(token), "revoked_at": None, "expires_at": {"$gt": now}})
    r = s and col("report_runs").find_one(live({"run_id": s["run_id"], **CLIENT_REPORT}))
    if not r or not r.get("html_path") or not col("products").find_one(live({"product_id": r["product_id"]})):
        return None
    path = Path(r["html_path"]).resolve()
    if not path.is_file() or not path.is_relative_to(generator.REPORT_DIR.resolve()):
        return None
    col("report_shares").update_one({"share_id": s["share_id"]}, {"$inc": {"views": 1}, "$set": {"last_view_at": now}})
    return path.read_text(encoding="utf-8")
