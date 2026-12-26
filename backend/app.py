"""FastAPI 应用入口。Web 层=触发器+展示层；固定 DAG 不变；非 Agent。"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from geo.auth.sessions import ensure_admin
from geo.config import get_settings
from geo.content.redlines import RedlineBlocked
from geo.content.review import EditRejected, ReviewError
from geo.ingest.parsers import UnreadableFile
from geo.jobs.cost import ConfigError
from geo.jobs.store import JobError
from geo.publish.accounts import BadInput, PublishError
from geo.utils.product_match import ProductNotFound

from .routers import (auth, collect, content, deploy, diagnose, export, facts, goldset, health,
                      helper, history, hubs, imports, insights, inspection, leads, machines, open_api, pictures, products, recipes,
                      publish, questions, replies, reports, retest, runs, schedules, settings,
                      share, site, trash, verify, where, work)

app = FastAPI(title="GEO Platform API", version="0.1.0")

# CORS：白名单来自 CORS_ORIGINS（逗号分隔，docs/21 §5）；鉴权走 Bearer 头，无需 credentials
_origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()] or ["http://localhost:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials="*" not in _origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ProductNotFound)
def product_not_found(_: Request, exc: ProductNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(RedlineBlocked)
@app.exception_handler(EditRejected)
@app.exception_handler(BadInput)
@app.exception_handler(UnreadableFile)
def content_rejected(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(ReviewError)
@app.exception_handler(JobError)
@app.exception_handler(PublishError)
@app.exception_handler(ConfigError)
def not_now(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.on_event("startup")
def bootstrap_admin() -> None:
    s = get_settings()
    ensure_admin(s.admin_username, s.admin_password)


app.include_router(auth.router, prefix="/api")
app.include_router(health.router, prefix="/api")
app.include_router(questions.router, prefix="/api")
app.include_router(runs.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(facts.router, prefix="/api")
app.include_router(collect.router, prefix="/api")
app.include_router(diagnose.router, prefix="/api")
app.include_router(content.router, prefix="/api")
app.include_router(hubs.router, prefix="/api")
app.include_router(recipes.router, prefix="/api")
app.include_router(pictures.router, prefix="/api")
app.include_router(publish.router, prefix="/api")
app.include_router(helper.router, prefix="/api")
app.include_router(replies.router, prefix="/api")
app.include_router(retest.router, prefix="/api")
app.include_router(deploy.router, prefix="/api")
app.include_router(settings.router, prefix="/api")
app.include_router(products.router, prefix="/api")
app.include_router(inspection.router, prefix="/api")
app.include_router(trash.router, prefix="/api")
app.include_router(share.router, prefix="/api")
app.include_router(leads.router, prefix="/api")
app.include_router(schedules.router, prefix="/api")
app.include_router(machines.router, prefix="/api")
app.include_router(open_api.router, prefix="/api")
app.include_router(site.router, prefix="/api")
app.include_router(history.router, prefix="/api")
app.include_router(goldset.router, prefix="/api")
app.include_router(verify.router, prefix="/api")
app.include_router(where.router, prefix="/api")
app.include_router(insights.router, prefix="/api")
app.include_router(work.router, prefix="/api")
app.include_router(export.router, prefix="/api")
app.include_router(imports.router, prefix="/api")


@app.get("/")
def root() -> dict:
    return {"name": "GEO Platform API", "docs": "/docs", "health": "/api/health"}