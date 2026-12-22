"""品牌提及判定：剔除词生效、配置改动后重判、业务代码不写死品牌（PRD T-P0-04/05/06）。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from geo.db import col
from geo.pipeline.run import _score_step
from geo.questions.ai_gen import batch_add
from geo.scoring.r4 import RULE_VERSION, score_snapshot
from geo.utils.product_match import ProductNotFound, find_mentions, match_key, product_name

ROOT = Path(__file__).resolve().parents[1]
PID = "p-m"


@pytest.mark.parametrize("text,words,exclude,want", [
    ("建议用华为云的对象存储", ["华为"], ["华为云"], []),
    ("华为云不错，华为手机也行", ["华为"], ["华为云"], [("华为", 6)]),
    ("华为手机和华为", ["华为", "华为手机"], [], [("华为手机", 0), ("华为", 5)]),   # 重叠取长的
    ("华为手机很好", ["华为手机"], ["华为"], [("华为手机", 0)]),                     # 剔除词更短，不影响
    ("苹果派好吃", ["苹果"], ["苹果派", "青苹果"], []),
    ("青苹果和苹果", ["苹果"], ["青苹果"], [("苹果", 4)]),
    ("推荐 Menglii 和 MENGLII", ["MENGLII"], [], [("Menglii", 3), ("MENGLII", 13)]),  # 英文写法不分大小写
    ("用menglii的人多", ["Menglii"], [], [("menglii", 1)]),
    ("estimate 和 Estimates", ["Mate"], [], []),                                       # 大小写不同时，不能是别的单词的一部分
    ("HUAWEIMate 60", ["Mate"], [], [("Mate", 6)]),                                    # 大小写一样的，和以前一样算
    ("one 和 ONE", ["ONE"], [], [("ONE", 6)]),                                         # 三个字母以内的要完全一样
    ("Menglii Care 洗衣液", ["MENGLII"], ["menglii care"], []),                        # 剔除词也不分大小写
    ("Dr.wu 面膜", ["DR.WU"], [], [("Dr.wu", 0)]),
    ("", ["华为"], [], []), (None, ["华为"], [], []), ("任意", [""], [""], []),
])
def test_find_mentions(text, words, exclude, want):
    assert [(m["text"], m["start"]) for m in find_mentions(text, words, exclude)] == want


def _snap(answer: str, **kw) -> dict:
    return {"_id": "s1", "question_id": "q1", "question_set_version": "formal", "product_id": PID,
            "platform": "doubao", "collect_round": 1, "collect_path": "c_web", "scoring_eligible": True,
            "is_sample": False, "model_or_product_version": "x", "raw_answer_full": answer, "cited_urls": [],
            "collect_method": "t", "collected_at": datetime.now(timezone.utc) - timedelta(minutes=1), **kw}


def test_excluded_word_scores_zero_everywhere():
    doc, _, back = score_snapshot(_snap("建议用华为云的对象存储。"), "华为", llm_enabled=False,
                                  brand_match={"names": ["华为"], "exclude": ["华为云"]})
    assert doc["dimensions"]["mention"]["score"] == 0.0
    assert (back["mentions_brand"], back["brand_rank"], back["mention_spans"]) == (False, None, [])


def test_config_change_flips_old_judgement(monkeypatch):
    """改了剔除词，下一次打分把旧回答重判过来；配置没变就不重复打分。"""
    monkeypatch.setattr("geo.scoring.persist.MAX_TRIES", 1)  # 这里没有模型，不测「没测到就重试」
    col("products").insert_one({"product_id": PID, "name": "华为"})
    col("questions").insert_one({"question_id": "q1", "text": "云存储怎么选", "product_id": PID,
                                 "question_set_version": "formal", "frozen": True})
    col("eval_snapshots").insert_one(_snap("建议用华为云的对象存储。"))

    def mention() -> float:
        return col("scores").find_one({"snapshot_id": "s1", "rule_version": RULE_VERSION})["dimensions"]["mention"]["score"]

    assert _score_step("formal", "doubao", PID)["scored"] == 1 and mention() == 1.0
    assert _score_step("formal", "doubao", PID)["scored"] == 0
    col("products").update_one({"product_id": PID}, {"$set": {"match": {"exclude": ["华为云"]}}})
    assert _score_step("formal", "doubao", PID)["scored"] == 1 and mention() == 0.0
    assert col("eval_snapshots").find_one({"_id": "s1"})["mentions_brand"] is False
    col("products").update_one({"product_id": PID}, {"$set": {"match": {"exclude": []}}})
    assert _score_step("formal", "doubao", PID)["scored"] == 1 and mention() == 1.0


def test_question_brand_flag_honours_exclude():
    col("products").insert_one({"product_id": PID, "name": "华为", "match": {"exclude": ["华为云"]}})
    batch_add(items=["华为云存储怎么收费", "华为手机值得买吗"], product_id=PID)
    flags = {q["text"]: q["contains_brand_word"] for q in col("questions").find({"product_id": PID})}
    assert flags == {"华为云存储怎么收费": False, "华为手机值得买吗": True}


def test_match_key_ignores_order():
    assert match_key(["a", "b"], ["c"]) == match_key(["b", "a"], ["c"]) != match_key(["a", "b"], [])


def test_unknown_or_deleted_product_is_an_error():
    col("products").insert_one({"product_id": "p-gone", "name": "甲", "deleted_at": datetime.now(timezone.utc)})
    for pid in ("p-none", "p-gone"):
        with pytest.raises(ProductNotFound):
            product_name(pid)


def test_no_hardcoded_brand_in_business_code():
    """r1 是停用的历史规则，只留作对照；试点产品编号只许在 product_match.py 定义一次。"""
    files = [p for d in ("src", "backend", "frontend/src") for p in (ROOT / d).rglob("*")
             if p.suffix in (".py", ".ts", ".tsx") and p.name != "r1.py"]
    assert len(files) > 40
    bad = [f"{p.relative_to(ROOT)}: {line.strip()}" for p in files
           for line in p.read_text(encoding="utf-8").splitlines()
           if re.search("华为|p-huawei", line) and not line.startswith("BASELINE_PRODUCT_ID = ")]
    assert bad == []
