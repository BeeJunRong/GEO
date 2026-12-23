"""薄服务层：调用 src/geo（questions/pipeline/report），不含业务决策。"""
from __future__ import annotations

from typing import Any

from geo.collector.doubao import DEFAULT_REPEATS
from geo.db import col
from geo.pipeline.run import run_pipeline
from geo.questions.seed import seed_question_set
from geo.report.generator import generate_report
from geo.utils.product_match import BASELINE_PRODUCT_ID, product_name


def list_questions(version: str) -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    docs = list(col("questions").find(live({"question_set_version": version}), {"_id": 0}))
    for d in docs:
        d["_id"] = str(d.get("_id"))
    return docs


def seed_questions(product_id: str = BASELINE_PRODUCT_ID) -> dict[str, Any]:
    return seed_question_set(product_id=product_id)


def trigger_run(version: str, platform: str = "doubao", brand: str | None = None,
                *, product_id: str, scope: str = "standard",
                collect_round: int | None = None, headless: bool = False,
              repeats: int = DEFAULT_REPEATS) -> dict[str, Any]:
    """触发全流程固定 DAG：采集→打分→诊断→报表（Web 唯一入口）。brand 缺省取产品名。"""
    return run_pipeline(version=version, platform=platform, do_collect=True, do_score=True,
                        do_diagnose=True, do_report=True, brand=brand, product_id=product_id,
                        scope=scope, collect_round=collect_round, headless=headless,
                        repeats=repeats, make_pdf=True)


def start_run(version: str, platform: str = "doubao", brand: str | None = None,
              *, product_id: str, scope: str = "standard",
              collect_round: int | None = None, headless: bool = False,
              repeats: int = DEFAULT_REPEATS) -> dict[str, Any]:
    """后台线程跑 trigger_run（eval_runs 追踪 stage/状态，前端轮询 /runs/current）。"""
    import threading
    product_name(product_id)  # 产品不存在时当场报错，不要等到后台线程里才失败

    def _job():
        try:
            trigger_run(version, platform=platform, brand=brand, product_id=product_id,
                        scope=scope, collect_round=collect_round, headless=headless,
                        repeats=repeats)
        except Exception as exc:  # noqa: BLE001  # 详情已写 eval_runs.error
            print(f"[run] 评测运行失败: {exc}")

    threading.Thread(target=_job, daemon=True, name=f"eval-run-{product_id}").start()
    return {"started": True, "product_id": product_id}


def list_reports(product_id: str, published_only: bool = False) -> list[dict[str, Any]]:
    from geo.utils.soft_delete import live
    query: dict[str, Any] = {"product_id": product_id}
    if published_only:
        query["published"] = True
    docs = list(col("report_runs").find(live(query), {"_id": 0})
                .sort("created_at", -1).limit(50))
    for d in docs:
        d["_id"] = str(d.get("_id"))
        if d.get("created_at"):
            d["created_at"] = str(d["created_at"])
    return docs


def make_report(version: str, platform: str = "doubao", language: str = "zh",
                brand: str | None = None, include_sample: bool = False,
                *, product_id: str) -> dict[str, Any]:
    return generate_report(version, platform, language=language, brand_name=brand,
                           include_sample=include_sample, make_pdf=True, product_id=product_id)