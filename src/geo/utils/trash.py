"""回收站：列出软删的数据并恢复（docs/21 §4）。

产品、文档是级联删除，恢复时只带回同一次操作删掉的下级数据，之前单独删的不动。
早期删除没有 delete_batch，按「上级删除后 60 秒内删掉的」认定为同一批。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..db import col
from .product_match import own
from .soft_delete import audit, live, purge

PRODUCT_CASCADE = ["questions", "brand_facts", "doc_chunks", "documents", "eval_snapshots",
                   "scores", "gap_reports", "content_drafts", "pending_facts", "publish_records",
                   "retest_comparisons", "report_runs",
                   "fact_history", "fact_versions", "review_queue", "gold_items", "gold_labels", "gold_runs",
                   "collect_jobs", "collect_tasks", "collect_raw", "eval_runs", "diagnose_runs",
                   "channel_accounts", "publish_tasks", "comments", "comment_posts", "reply_answers",
                   "metric_snapshots", "special_diagnoses", "tasks", "report_shares", "schedules",
                   "site_checks", "site_visits", "open_keys", "link_pool", "pictures", "writing_recipes", "lead_forms", "leads"]
# 发布记录和回过的评论至少留三年（docs/25 §6.1）。彻底删除产品时，按这个时间字段只删更早的
KEPT = {"publish_records": "published_at", "publish_tasks": "updated_at", "comments": "sent_at"}
KEEP_FOR = timedelta(days=3 * 366)
DOCUMENT_CASCADE = ["doc_chunks", "brand_facts"]
LEGACY_WINDOW = timedelta(seconds=60)

# 类型 -> (集合, 编号字段, 列表里显示哪个字段)
KINDS: dict[str, tuple[str, str, str]] = {
    "product": ("products", "product_id", "name"),
    "document": ("documents", "doc_id", "filename"),
    "question": ("questions", "question_id", "text"),
    "fact": ("brand_facts", "fact_id", "fact"),
    "report": ("report_runs", "run_id", "run_id"),
    "draft": ("content_drafts", "draft_id", "title"),
    "pending": ("pending_facts", "pending_id", "missing_desc"),
    "publish": ("publish_records", "record_id", "published_url"),
    "comparison": ("retest_comparisons", "comparison_id", "comparison_id"),
    "picture": ("pictures", "picture_id", "note"),
}


def purge_product(product_id: str) -> dict[str, int]:
    """彻底删除一个产品：先删截图和报表文件，再删记录。只删这两个目录里的文件。三年内的发布记录和回过的评论留着。"""
    from ..collector.doubao import SCREENSHOT_DIR
    from ..report.generator import REPORT_DIR
    mine = {"product_id": product_id}
    paths = [d.get(k) for name, keys in (("report_runs", ("html_path", "pdf_path")), ("eval_snapshots", ("screenshot_path",)))
             for d in col(name).find(mine, dict.fromkeys(keys, 1)) for k in keys]
    for p in (Path(x).resolve() for x in paths if x):
        if p.is_relative_to(REPORT_DIR.resolve()) or p.is_relative_to(SCREENSHOT_DIR.resolve()):
            p.unlink(missing_ok=True)
    old = datetime.now(timezone.utc) - KEEP_FOR
    kept = {name: {**mine, field: {"$lt": old}} for name, field in KEPT.items()}
    kept["comments"] = {**mine, "$or": [{"sent_at": None}, {"sent_at": {"$lt": old}}]}  # 没回过的没有理由再留着
    # 留着的发布记录里用到的图也留着，不然档案不全
    used = {x["picture_id"] for name in ("publish_records", "publish_tasks")
            for d in col(name).find({**mine, KEPT[name]: {"$gte": old}}, {"content.images": 1}) for x in (d.get("content") or {}).get("images") or []}
    kept["pictures"] = {**mine, "picture_id": {"$nin": list(used)}}
    return {name: purge(name, kept.get(name, mine)) for name in [*PRODUCT_CASCADE, "products"]}


class RestoreConflict(ValueError):
    """现在不能恢复：上级还在回收站，或同样的数据已经重新录入。"""


def _same_batch(parent: dict[str, Any]) -> dict[str, Any]:
    if parent.get("delete_batch"):
        return {"delete_batch": parent["delete_batch"]}
    at = parent["deleted_at"]
    return {"delete_batch": None, "deleted_at": {"$gte": at, "$lte": at + LEGACY_WINDOW}}


def _with_document(product_id: str) -> set[Any]:
    """跟着文档一起删掉的事实：恢复文档就会带回来，不单独列出。"""
    ids: set[Any] = set()
    for d in col("documents").find({"product_id": product_id, "deleted_at": {"$ne": None}}):
        ids |= {f["_id"] for f in col("brand_facts").find({"doc_id": d["doc_id"], **_same_batch(d)}, {"_id": 1})}
    return ids


def _item(kind: str, doc: dict[str, Any]) -> dict[str, Any]:
    _, key, title = KINDS[kind]
    return {"kind": kind, "id": doc.get(key), "title": str(doc.get(title) or doc.get(key) or "")[:120],
            "deleted_at": doc["deleted_at"], "deleted_by": doc.get("deleted_by")}


def list_trash(product_id: str) -> list[dict[str, Any]]:
    """所有已删产品，加上当前产品下已删的数据，新删的在前。产品自己已删时只列产品。"""
    gone = {"deleted_at": {"$ne": None}}
    out = [_item("product", d) for d in col("products").find(gone)]
    if col("products").find_one(live({"product_id": product_id})):
        skip = _with_document(product_id)
        for kind, (name, _, _) in KINDS.items():
            if kind != "product":
                out += [_item(kind, d) for d in col(name).find({**gone, "product_id": own(product_id)}, dict.fromkeys(KINDS[kind][1:] + ("deleted_at", "deleted_by"), 1))
                        if d["_id"] not in skip]
    return sorted(out, key=lambda x: x["deleted_at"], reverse=True)


def _check_conflict(kind: str, doc: dict[str, Any]) -> None:
    pid = doc.get("product_id")
    if kind != "product" and pid and not col("products").find_one(live({"product_id": pid})):
        raise RestoreConflict("所属产品已删除，请先恢复产品")
    if kind == "document" and doc.get("file_hash") and col("documents").find_one(
            live({"file_hash": doc["file_hash"], "product_id": pid})):
        raise RestoreConflict("同一份文件已经重新导入，不能重复恢复")
    if kind == "picture" and col("pictures").find_one(live({"file_hash": doc.get("file_hash"), "product_id": pid}), {"_id": 1}):
        raise RestoreConflict("同一张图已经重新上传，不能重复恢复")
    if kind == "fact" and col("brand_facts").find_one(
            live({"fact": doc.get("fact"), "product_id": pid})):
        raise RestoreConflict("同一条事实已经重新录入，不能重复恢复")


def restore(kind: str, item_id: str, product_id: str, actor: dict[str, Any] | None = None) -> dict[str, int]:
    """恢复一条；产品和文档连同同一批删掉的下级一起恢复。返回 {集合: 恢复条数}。"""
    if kind not in KINDS:
        raise KeyError(kind)
    name, key, _ = KINDS[kind]
    query: dict[str, Any] = {key: item_id, "deleted_at": {"$ne": None}}
    if kind != "product":
        query["product_id"] = own(product_id)
    doc = col(name).find_one(query, sort=[("deleted_at", -1)])
    if not doc:
        raise KeyError(item_id)
    _check_conflict(kind, doc)

    undo = {"$set": {"deleted_at": None}, "$unset": {"delete_batch": "", "deleted_by": ""}}
    children = {"product": PRODUCT_CASCADE, "document": DOCUMENT_CASCADE}.get(kind, [])
    batch = _same_batch(doc) if children else {}
    counts = {c: n for c in children
              if (n := col(c).update_many({key: item_id, "deleted_at": {"$ne": None}, **batch}, undo).modified_count)}
    counts[name] = counts.get(name, 0) + col(name).update_one({"_id": doc["_id"]}, undo).modified_count
    audit(f"restore_{kind}", actor=actor, target=item_id, detail=counts)
    return counts
