"""MongoDB 访问层。库名 geo；连接走 .env/配置，密钥不进代码。"""
from __future__ import annotations

from typing import Any

from pymongo import MongoClient
from pymongo.database import Database

from .config import get_settings

_client: MongoClient | None = None
_db: Database | None = None


def get_client() -> MongoClient:
    global _client
    if _client is None:
        _client = MongoClient(get_settings().mongo_uri, serverSelectionTimeoutMS=5000)
    return _client


def get_db() -> Database:
    global _db
    if _db is None:
        _db = get_client()[get_settings().mongo_db]
    return _db


def ping() -> bool:
    try:
        get_client().admin.command("ping")
        return True
    except Exception:
        return False


# 集合名常量（与 docs/02 一致）
COLLECTIONS = {
    "questions": "questions",
    "eval_snapshots": "eval_snapshots",
    "scores": "scores",
    "brand_facts": "brand_facts",
    "gap_reports": "gap_reports",
    "content_drafts": "content_drafts",
    "publish_records": "publish_records",
    "report_runs": "report_runs",
    "report_shares": "report_shares",
    "schedules": "schedules",
    "machines": "machines",
    "collect_sessions": "collect_sessions",
    "pending_facts": "pending_facts",
    "retest_comparisons": "retest_comparisons",
    "documents": "documents",
    "doc_chunks": "doc_chunks",
    "companies": "companies",
    "products": "products",
    "eval_runs": "eval_runs",
    "diagnose_runs": "diagnose_runs",
    # 提到率真的掉了：等负责人确认的专项诊断
    "special_diagnoses": "special_diagnoses",
    "users": "users",
    "sessions": "sessions",
    "audit_logs": "audit_logs",
    "settings": "settings",
    "llm_usage": "llm_usage",  # 模型花费：按天、用途、品牌、模型加起来，不含内容
    # 评测集
    "gold_items": "gold_items",
    "gold_labels": "gold_labels",
    "gold_runs": "gold_runs",
    # 事实库：修改历史、固定版本
    "fact_history": "fact_history",
    "fact_versions": "fact_versions",
    # 采集任务
    "collect_jobs": "collect_jobs",
    "collect_tasks": "collect_tasks",
    "collect_raw": "collect_raw",  # 接口原始返回，单独放，免得查进度时跟着读出来
    "collect_limits": "collect_limits",  # 次数计数、浏览器占用、执行进程是否在运行
    "assist_inputs": "assist_inputs",  # 远程输入：网页写入，执行进程取走就删
    # 发布：渠道账号（不含密钥）、发布任务
    "channel_accounts": "channel_accounts",
    "publish_tasks": "publish_tasks",
    # 评论回复：评论（正文已遮住个人信息）、评论在哪条内容下面、标准答案
    "comments": "comments",
    "comment_posts": "comment_posts",
    "reply_answers": "reply_answers",
    # 判为「矛盾」的说法，等人复核
    "review_queue": "review_queue",
    # 网站资料表：哪些网站能发、怎么发，所有品牌共用
    "site_profiles": "site_profiles",
    # 每家 AI 每一轮的汇总数，能从回答和打分重算出来
    "metric_snapshots": "metric_snapshots",
    # 任务和排期：谁在几号前做什么
    "tasks": "tasks",
    # 官网：每次检查的结果、从访问日志里数出来的爬虫来访；对外接口的钥匙（只存哈希）
    "site_checks": "site_checks",
    "site_visits": "site_visits",
    "link_pool": "link_pool",
    # 图片库：图片本身也存在这里，跟着数据库一起备份
    "pictures": "pictures",
    "writing_recipes": "writing_recipes",  # 品牌自己改的写稿要求，一版一条，试写的结果放在里面
    # 官网留言表和收到的留言。留言里有联系方式，到期抹掉
    "lead_forms": "lead_forms",
    "leads": "leads",
    "helpers": "helpers",
    "open_keys": "open_keys",
}


def col(name: str) -> Any:
    return get_db()[COLLECTIONS[name]]