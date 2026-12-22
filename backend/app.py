"""FastAPI 应用入口。Web 层=触发器+展示层；固定 DAG 不变；非 Agent。"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routers import (collect, content, deploy, diagnose, facts, health, inspection,
                      products, publish, questions, reports, retest, runs, settings)

app = FastAPI(title="GEO Platform API", version="0.1.0")

# 首期内网无鉴权（W-04）；对外暴露前需加鉴权（见 docs/13 §9 / 风险）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router, prefix="/api")
app.include_router(questions.router, prefix="/api")
app.include_router(runs.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(facts.router, prefix="/api")
app.include_router(collect.router, prefix="/api")
app.include_router(diagnose.router, prefix="/api")
app.include_router(content.router, prefix="/api")
app.include_router(publish.router, prefix="/api")
app.include_router(retest.router, prefix="/api")
app.include_router(deploy.router, prefix="/api")
app.include_router(settings.router, prefix="/api")
app.include_router(products.router, prefix="/api")
app.include_router(inspection.router, prefix="/api")


@app.get("/")
def root() -> dict:
    return {"name": "GEO Platform API", "docs": "/docs", "health": "/api/health"}