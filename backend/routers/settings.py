"""设置路由：公司名 / 账号（用户+口令）/ LLM API 配置。docs/17 §3、docs/21 §3。"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from geo import alerts, notify
from geo.db import col
from geo.llm import models, usage
from geo.llm.client import LLMError, backup_models, probe
from geo.utils.soft_delete import live, soft_delete

from ..deps import ADMIN, ALL_ROLES, STAFF, require_role

router = APIRouter(prefix="/settings", tags=["settings"])


# ---- LLM API（settings 集合覆盖 .env） ----

@router.get("/llm")
def get_llm(user: dict = Depends(require_role(*STAFF))) -> dict[str, Any]:
    return models.view()


class BackupIn(BaseModel):
    id: str = ""  # 已经存过的那一个。密钥不填就保持原来的，换了地址要重新填
    base_url: str = Field(max_length=500)
    model: str = Field(max_length=200)
    api_key: str = Field("", max_length=500)
    price_in: float | None = None
    price_out: float | None = None


class LlmIn(BaseModel):
    """只改填了的几项。单价是每百万 token 多少元，传 null 就是清掉。"""
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    price_in: float | None = None
    price_out: float | None = None
    month_cap: float | None = None
    backups: list[BackupIn] | None = None


@router.put("/llm")
def put_llm(b: LlmIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    new = b.model_dump(exclude_unset=True)
    if new.get("backups", []) is None:
        del new["backups"]
    try:
        return models.save(new, user)
    except (LLMError, ValueError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post("/llm/probe")
def post_llm_probe(user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    ok, msg = probe()
    found = [(m["model"], *probe(m=m)) for m in backup_models()]
    return {"ok": ok, "msg": msg, "backups": [{"model": name, "ok": o, "msg": why} for name, o, why in found]}


@router.get("/llm/usage")
def get_llm_usage(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """这个月模型花了多少、花在哪里。各个品牌合在一起，只给管理员看。"""
    return usage.summary(month)


# ---- 公司（单公司部署：名称由用户在「输入公司」里填写） ----

@router.get("/company")
def get_company(user: dict = Depends(require_role(*STAFF))) -> dict[str, Any] | None:
    c = col("companies").find_one({}, sort=[("created_at", 1)])
    if not c:
        return None
    return {"company_id": c["company_id"], "name": c.get("name", "")}


class CompanyIn(BaseModel):
    name: str


@router.put("/company")
def put_company(b: CompanyIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    from geo.utils.soft_delete import audit
    name = b.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="公司名不能为空")
    c = col("companies").find_one({}, sort=[("created_at", 1)])
    if c:
        col("companies").update_one({"company_id": c["company_id"]}, {"$set": {"name": name}})
        cid = c["company_id"]
    else:
        cid = f"c-{secrets.token_hex(4)}"
        col("companies").insert_one({"company_id": cid, "name": name,
                                     "created_at": datetime.now(timezone.utc)})
        # 无公司时建的产品回填归属
        col("products").update_many({"company_id": None}, {"$set": {"company_id": cid}})
    audit("update_company", actor=user, target=cid, detail={"name": name})
    return {"company_id": cid, "name": name}


# ---- 通知（docs/31 §4.4） ----

class NotifyIn(BaseModel):
    webhook_url: str | None = None
    on: dict[str, bool] | None = None


@router.get("/notify")
def get_notify(user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    return notify.view()


@router.put("/notify")
def put_notify(b: NotifyIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    try:
        return notify.save(b.webhook_url, b.on, user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/notify/test")
def post_notify_test(user: dict = Depends(require_role(ADMIN))) -> dict[str, bool]:
    return {"ok": alerts.send_test()}


# ---- 账号（用户+口令，仅 admin） ----

@router.get("/users")
def list_users(user: dict = Depends(require_role(ADMIN))) -> list[dict[str, Any]]:
    out = []
    for u in col("users").find(live({}), {"_id": 0, "password_hash": 0}):
        u["created_at"] = str(u["created_at"]) if u.get("created_at") else None
        out.append(u)
    return out


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "operator"
    products: list[str] | None = None


@router.post("/users")
def post_user(b: UserIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    from geo.auth.passwords import hash_password
    from geo.utils.soft_delete import audit
    username, password = b.username.strip(), b.password
    if not username or not password:
        raise HTTPException(status_code=422, detail="用户名与口令必填")
    if b.role not in ALL_ROLES:
        raise HTTPException(status_code=422, detail=f"角色须为 {'/'.join(ALL_ROLES)}")
    if col("users").find_one(live({"username": username})):  # 停用的不算，同名可以重新开
        raise HTTPException(status_code=409, detail="用户名已存在")
    doc = {"user_id": f"u-{secrets.token_hex(4)}", "username": username,
           "password_hash": hash_password(password), "role": b.role,
           "products": b.products or [], "created_at": datetime.now(timezone.utc)}
    col("users").insert_one(doc)
    audit("create_user", actor=user, target=username, detail={"role": b.role})
    doc.pop("password_hash", None)
    doc.pop("_id", None)
    doc["created_at"] = str(doc["created_at"])
    return doc


class UserUpdIn(BaseModel):
    password: str | None = None
    role: str | None = None
    products: list[str] | None = None


@router.put("/users/{user_id}")
def put_user(user_id: str, b: UserUpdIn, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    from geo.auth.passwords import hash_password
    from geo.utils.soft_delete import audit
    target = col("users").find_one(live({"user_id": user_id}))
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    upd: dict[str, Any] = {}
    if b.password:
        upd["password_hash"] = hash_password(b.password)
    if b.role:
        if b.role not in ALL_ROLES:
            raise HTTPException(status_code=422, detail=f"角色须为 {'/'.join(ALL_ROLES)}")
        if target["role"] == "admin" and b.role != "admin" and \
                col("users").count_documents(live({"role": "admin"})) <= 1:
            raise HTTPException(status_code=409, detail="不能移除最后一个 admin")
        upd["role"] = b.role
    if b.products is not None:
        upd["products"] = b.products
    if not upd:
        raise HTTPException(status_code=422, detail="无可更新字段")
    col("users").update_one({"user_id": user_id}, {"$set": upd})
    if "password_hash" in upd:
        col("sessions").delete_many({"user_id": user_id})  # 改密即踢会话
    audit("update_user", actor=user, target=target["username"],
          detail={"fields": [k for k in upd if k != "password_hash"]})
    return {"ok": True}


@router.delete("/users/{user_id}")
def del_user(user_id: str, user: dict = Depends(require_role(ADMIN))) -> dict[str, Any]:
    """停用：只做标记，之后登不上，列表里也没有。"""
    target = col("users").find_one(live({"user_id": user_id}))
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user_id == user["user_id"]:
        raise HTTPException(status_code=409, detail="不能停用自己")
    if target["role"] == "admin" and col("users").count_documents(live({"role": "admin"})) <= 1:
        raise HTTPException(status_code=409, detail="不能停用最后一个 admin")
    soft_delete("users", {"user_id": user_id}, actor=user, action="delete_user", target=target["username"])
    col("sessions").delete_many({"user_id": user_id})
    return {"ok": True}
