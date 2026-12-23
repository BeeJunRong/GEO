"""依赖注入 + src 路径引导。后端复用 src/geo，不重写评测逻辑。"""
from __future__ import annotations

import sys
from pathlib import Path

# 引导 src 到 path（backend/ 与 src/ 同级）
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from fastapi import HTTPException, Request  # noqa: E402

from geo.auth.sessions import get_session  # noqa: E402
from geo.config import get_settings  # noqa: E402
from geo.db import get_db, ping  # noqa: E402

# 六角色（docs/21 §1）
ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR, EDITOR, CLIENT = (
    "admin", "operator", "fact_reviewer", "annotator", "editor", "client")
ALL_ROLES = (ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR, EDITOR, CLIENT)
STAFF = (ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR, EDITOR)  # client 之外的内部角色


def db():
    return get_db()


def settings():
    return get_settings()


def health() -> dict:
    return {"mongo": ping()}


def user_from_request(request: Request) -> dict | None:
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else ""
    if not token and request.url.path == "/api/runs/stream":
        # EventSource 无法带 Header；query token 仅允许用于运行进度 SSE。
        token = request.query_params.get("token", "")
    return get_session(token)


def current_user(request: Request) -> dict:
    user = user_from_request(request)
    if not user:
        raise HTTPException(status_code=401, detail="未登录或会话过期")
    return user


def require_role(*roles: str):
    """依赖工厂：未登录 401；角色不在集合内 403。"""
    def dep(request: Request) -> dict:
        user = current_user(request)
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="无权执行该操作")
        return user
    return dep


def check_doc(collection: str, query: dict, user: dict) -> dict | None:
    """按编号操作时，用数据自己的 product_id 做隔离校验。查不到返回 None，由调用方处理。"""
    from geo.db import col
    from geo.utils.product_match import BASELINE_PRODUCT_ID
    doc = col(collection).find_one(query)
    if doc:
        check_product(doc.get("product_id") or BASELINE_PRODUCT_ID, user)
    return doc


def check_product(product_id: str, user: dict) -> None:
    """产品隔离：先检查授权，再确认产品存在且未软删除。"""
    if user["role"] == ADMIN:
        return
    if product_id not in (user.get("products") or []):
        raise HTTPException(status_code=403, detail="无权访问该产品")
    from geo.db import col
    from geo.utils.soft_delete import live
    product = col("products").find_one(live({"product_id": product_id}), {"product_id": 1})
    if not product:
        raise HTTPException(status_code=404, detail="产品不存在或已删除")