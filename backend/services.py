"""薄服务层：调用 src/geo（questions/pipeline/report），不含业务决策。"""
from __future__ import annotations

from typing import Any

from geo.db import col
from geo.pipeline.run import run_pipeline
from geo.questions.seed import seed_question_set
from geo.report.generator import generate_report


def list_questions(version: str) -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    docs = list(col("questions").find(live({"question_set_version": version}), {"_id": 0}))
    for d in docs:
        d["_id"] = str(d.get("_id"))
    return docs


def seed_questions(product_id: str = "p-huawei-phone") -> dict[str, Any]:
    return seed_question_set(product_id=product_id)


def trigger_run(version: str, platform: str = "doubao", do_score: bool = True,
                do_report: bool = True, brand: str = "华为手机",
                product_id: str = "p-huawei-phone") -> dict[str, Any]:
    """触发评测运行。首期 collect=False（采集需交互登录，走 CLI run_collect.py）。"""
    return run_pipeline(version=version, platform=platform, do_collect=False,
                        do_score=do_score, do_report=do_report, brand=brand, product_id=product_id)


def list_reports(product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    docs = list(col("report_runs").find(live({"product_id": product_id}), {"_id": 0})
                .sort("created_at", -1).limit(50))
    for d in docs:
        d["_id"] = str(d.get("_id"))
        if d.get("created_at"):
            d["created_at"] = str(d["created_at"])
    return docs


def make_report(version: str, platform: str = "doubao", language: str = "zh",
                brand: str = "华为手机", include_sample: bool = False,
                product_id: str = "p-huawei-phone") -> dict[str, Any]:
    return generate_report(version, platform, language=language, brand_name=brand,
                           include_sample=include_sample, make_pdf=False, product_id=product_id)