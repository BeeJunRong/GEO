"""问句集入库（幂等）。跑过的版本冻结永久留存；改版只升版本。"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ..db import col
from ..utils.product_match import BASELINE_PRODUCT_ID

# seed.py 位于 src/geo/questions/，需 parents[3] 才到项目根 GEO/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_V1 = PROJECT_ROOT / "data" / "questions" / "v1.yaml"

REQUIRED_QUESTION_FIELDS = {
    "question_id", "text", "intent_layer", "contains_brand_word", "is_time_sensitive",
}


def _validate(data: dict[str, Any]) -> None:
    qs = data.get("questions") or []
    if not qs:
        raise ValueError("问句集为空")
    seen: set[str] = set()
    for q in qs:
        missing = REQUIRED_QUESTION_FIELDS - set(q)
        if missing:
            raise ValueError(f"问句缺字段 {missing}: {q}")
        text: str = q["text"]
        n = len(text)
        if not (10 <= n <= 25):
            raise ValueError(f"问句字数越界(10-25): {q['question_id']} {text} ({n}字)")
        if q["question_id"] in seen:
            raise ValueError(f"question_id 重复: {q['question_id']}")
        seen.add(q["question_id"])
        if q["contains_brand_word"] and q["intent_layer"] != "G":
            raise ValueError(f"非G层不得含品牌名: {q['question_id']}")


def seed_question_set(yaml_path: str | Path | None = None, dry_run: bool = False,
                      product_id: str = BASELINE_PRODUCT_ID) -> dict[str, Any]:
    """入库问句集（正式池 formal）。幂等：同 (version, question_id) 覆盖；冻结后置 frozen=True。"""
    path = Path(yaml_path) if yaml_path else DEFAULT_V1
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    _validate(data)

    version = data["version"]
    brand_baseline = data.get("brand_baseline", "huawei_phone")
    questions = col("questions")
    questions.create_index([("question_set_version", 1), ("question_id", 1)], unique=True)
    questions.create_index([("intent_layer", 1)])

    now = datetime.now(timezone.utc)
    inserted = updated = 0
    for q in data["questions"]:
        doc = {
            "question_set_version": version,
            "question_id": q["question_id"],
            "text": q["text"],
            "intent_layer": q["intent_layer"],
            "contains_brand_word": bool(q["contains_brand_word"]),
            "is_time_sensitive": bool(q["is_time_sensitive"]),
            "brand_baseline": brand_baseline,
            "frozen": True,  # 跑过的版本永久留存、冻结
            "product_id": product_id,
            "updated_at": now,
        }
        if dry_run:
            continue
        res = questions.update_one(
            {"question_set_version": version, "question_id": q["question_id"]},
            {"$set": doc, "$setOnInsert": {"created_at": now, "created_by": "lead"}},
            upsert=True,
        )
        if res.upserted_id:
            inserted += 1
        else:
            updated += 1

    return {
        "version": version,
        "total": len(data["questions"]),
        "inserted": inserted,
        "updated": updated,
        "dry_run": dry_run,
        "brand_word_ratio": round(
            sum(1 for q in data["questions"] if q["contains_brand_word"]) / len(data["questions"]), 3
        ),
    }