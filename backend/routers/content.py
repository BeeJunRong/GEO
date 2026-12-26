"""内容路由：写新内容（排队）、改有问题的一段、草稿对比与两人审核、缺证据清单。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from geo.content import checklist, evidence, export, outside, pictures
from geo.content.compare import diff_rows
from geo.content.formats import FORMATS
from geo.content.generator import cancel_draft, queue_draft
from geo.content.patch import patch_for_gap
from geo.content.review import edit_draft, last_text, publish_block, review_draft
from geo.db import col
from geo.jobs.store import JobError, ensure_indexes, worker_alive
from geo.publish import sites
from geo.utils.product_match import own
from geo.utils.soft_delete import audit, live
from geo.work import batch
from geo.work.evidence import trace

from ..deps import ADMIN, ANNOTATOR, EDITOR, FACT_REVIEWER, OPERATOR, STAFF, check_doc, check_product, require_role

router = APIRouter(prefix="/content", tags=["content"])

_DRAFT = require_role(ADMIN, EDITOR)  # 草稿生成/编辑/删除
_VIEW = require_role(ADMIN, EDITOR, FACT_REVIEWER)  # 看草稿、审核
_REVIEWERS = {"editor": (ADMIN, EDITOR), "fact": (ADMIN, FACT_REVIEWER)}  # 哪项审核归谁
_PENDING = require_role(ADMIN, OPERATOR, FACT_REVIEWER, ANNOTATOR)  # 待补队列处理
_EVIDENCE = require_role(*STAFF)  # 看缺证据清单、导出表格
_FILL = require_role(ADMIN, OPERATOR, FACT_REVIEWER)  # 导入客户填好的表格，和知识库导入一样

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILES = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "md": "text/markdown; charset=utf-8", "zip": "application/zip"}


@router.get("/formats")
def get_formats(user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    """能选的稿型和网站。不能发的网站不列。"""
    return {"formats": [{"id": k, "label": f.label, "where": f.where, "version": f.version} for k, f in FORMATS.items()],
            "sites": [{k: s[k] for k in ("site_id", "name", "formats", "publish", "ad_label")} for s in sites.load() if s["publish"] != "no"],
            "worker_alive": worker_alive()}


@router.post("/generate")
def post_generate(gap_id: str = "", question_id: str = "", format: Literal["qa", "compare", "product", "social"] = "qa", site: str = "", entity: str = "",
                  product_id: str = Query(...), user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    """只排队，由执行进程在后台写。给缺口，或者直接给问题。"""
    check_product(product_id, user)
    if site and site not in {s["site_id"] for s in sites.load()}:
        raise HTTPException(status_code=422, detail="没有登记过这个网站")
    ensure_indexes()
    try:  # 实体缺省取产品名（产品即品牌）
        res = queue_draft(gap_id, format, site, entity or None, product_id=product_id, actor=user, question_id=question_id or None)
    except JobError:
        raise  # 正在写，转 409
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit("content_generated", actor=user, target=gap_id or question_id, detail={"status": res["status"], "draft_id": res.get("draft_id"), "format": format, "site": site})
    return res


class BatchIn(BaseModel):
    product_id: str
    question_ids: list[str] = Field(min_length=1, max_length=batch.MOST)
    format: Literal["qa", "compare", "product", "social"]


@router.post("/generate/batch")
def post_generate_batch(b: BatchIn, user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    """选好的几题各写一篇，只排队。写不了的跳过，说明原因。"""
    check_product(b.product_id, user)
    ensure_indexes()
    return batch.write_many(b.product_id, b.question_ids, b.format, user)


@router.post("/patch")
def post_patch(gap_id: str, product_id: str = Query(...), user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    """按查出来的原因改自己的页面，只改有问题的一段。"""
    check_product(product_id, user)
    try:
        res = patch_for_gap(gap_id, product_id=product_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="缺口不存在") from exc
    audit("content_patched", actor=user, target=gap_id, detail={"status": res["status"], "draft_id": res.get("draft_id")})
    return res


def _state(d: dict[str, Any]) -> dict[str, Any]:
    """审核状态，早期草稿没有这几个字段。block 是现在不能投放的原因，空串表示可以。"""
    block = publish_block(d)
    return {"rev": d.get("rev") or 1, "reviews": d.get("reviews") or {}, "publishable": not block, "block": block}


@router.get("/drafts")
def get_drafts(product_id: str = Query(...),
               user: dict = Depends(_VIEW)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ds = list(col("content_drafts").find(live({"product_id": own(product_id)}), {"before": 0, "steps": 0}).sort("created_at", -1))
    for d in ds:
        d["_id"] = str(d["_id"])
        d.update(_state(d))
    return ds


def _draft(draft_id: str, user: dict) -> dict[str, Any]:
    d = check_doc("content_drafts", live({"draft_id": draft_id}), user)
    if not d:
        raise HTTPException(status_code=404, detail="草稿不存在或已删除")
    return d


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, user: dict = Depends(_VIEW)) -> dict[str, Any]:
    """一份草稿的全文、逐段对比、引用的事实，和写作过程里提纲用到的事实。新写的内容没有改前，对比里左边是空的。"""
    d = _draft(draft_id, user)

    def facts(ids: list[str]) -> list[dict[str, Any]]:
        return list(col("brand_facts").find(live({"fact_id": {"$in": ids}}), {"_id": 0, "fact_id": 1, "fact": 1, "source_url": 1}))
    planned = [i for s in d.get("steps") or [] if s["step"] == "plan" for p in s["out"]["points"] for i in p["fact_ids"]]
    return {**d, "_id": str(d["_id"]), **_state(d), "rows": diff_rows(d.get("before") or {}, d), "last_text": last_text(d),
            "facts": facts(d.get("used_fact_ids") or []), "step_facts": facts(planned),
            "evidence": trace(d["product_id"], d.get("question_id"), d.get("gap_id"))}


@router.get("/drafts/{draft_id}/export")
def get_export(draft_id: str, format: Literal["docx", "md"] = "docx", user: dict = Depends(_VIEW)) -> Response:
    """导出这一版。Markdown 带配图的是一个压缩包。"""
    d = _draft(draft_id, user)
    body, kind = (export.word(d), "docx") if format == "docx" else export.markdown(d)
    audit("draft_exported", actor=user, target=draft_id, detail={"format": format, "rev": d.get("rev") or 1})
    return Response(body, media_type=FILES[kind], headers={
        "Content-Disposition": f"attachment; filename=\"draft.{kind}\"; filename*=UTF-8''{quote(d.get('title') or '稿子', safe='')}.{kind}"})


class EditIn(BaseModel):
    rev: int
    title: str
    summary: str
    body_paragraphs: list[str]


@router.put("/drafts/{draft_id}")
def put_draft(draft_id: str, e: EditIn, user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    new = {"title": e.title.strip(), "summary": e.summary.strip(),
           "body_paragraphs": [p.strip() for p in e.body_paragraphs if p.strip()]}
    return edit_draft(_draft(draft_id, user), new, e.rev, user)


class PlacedIn(BaseModel):
    picture_id: str
    after: int  # 放在第几段后面，从 1 数起


class PicturesIn(BaseModel):
    rev: int
    pictures: list[PlacedIn]


@router.put("/drafts/{draft_id}/pictures")
def put_pictures(draft_id: str, p: PicturesIn, user: dict = Depends(_DRAFT)) -> dict[str, int]:
    """换配图。变了就要重新审。"""
    return {"rev": pictures.put(_draft(draft_id, user), p.rev, [(x.picture_id, x.after) for x in p.pictures], user)}


class ReviewIn(BaseModel):
    kind: Literal["editor", "fact"]
    ok: bool
    rev: int  # 看的是哪一版
    note: str = ""


@router.post("/drafts/{draft_id}/review")
def post_review(draft_id: str, r: ReviewIn, user: dict = Depends(_VIEW)) -> dict[str, Any]:
    if user["role"] not in _REVIEWERS[r.kind]:
        raise HTTPException(status_code=403, detail="你的角色不能做这项审核")
    return review_draft(_draft(draft_id, user), r.kind, r.ok, r.note, r.rev, user)


@router.get("/pending")
def get_pending(product_id: str = Query(...),
                user: dict = Depends(_PENDING)) -> list[dict[str, Any]]:
    check_product(product_id, user)
    ps = list(col("pending_facts").find(live({"status": "pending", "product_id": own(product_id)})))
    for p in ps:
        p["_id"] = str(p["_id"])
    return ps


@router.get("/evidence")
def get_evidence(product_id: str = Query(...), user: dict = Depends(_EVIDENCE)) -> dict[str, Any]:
    """缺哪些资料，影响几个问题，补到哪一步了。"""
    check_product(product_id, user)
    return {"rows": evidence.listing(product_id)}


@router.get("/evidence/export")
def get_evidence_export(product_id: str = Query(...), user: dict = Depends(_EVIDENCE)) -> Response:
    check_product(product_id, user)
    return Response(evidence.export(product_id), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="evidence.xlsx"'})


@router.post("/evidence/import")
async def post_evidence_import(file: UploadFile = File(...), confirm: bool = False, product_id: str = Query(...),
                               user: dict = Depends(_FILL)) -> dict[str, Any]:
    """confirm 为假只预览，不写库。导入的都是待确认。"""
    check_product(product_id, user)
    name = Path(file.filename or "").name
    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(name).suffix or ".bin") as tmp:
        tmp.write(await file.read())
    try:
        res = evidence.import_answers(Path(tmp.name), name, product_id, confirm=confirm)
    finally:
        os.unlink(tmp.name)
    if confirm:
        audit("evidence_imported", actor=user, target=name, detail={"product_id": product_id, "added": res["added"], "counts": res["counts"]})
    return res


class RewriteIn(BaseModel):
    keys: list[str]


@router.post("/evidence/rewrite")
def post_evidence_rewrite(r: RewriteIn, product_id: str = Query(...), user: dict = Depends(_DRAFT)) -> dict[str, Any]:
    """资料确认后，把受影响的稿重新排队。"""
    check_product(product_id, user)
    ensure_indexes()
    res = evidence.rewrite(product_id, r.keys, user)
    audit("evidence_rewrite", actor=user, target=product_id, detail={"keys": r.keys, "draft_ids": res["draft_ids"]})
    return res


@router.get("/checklist")
def get_checklist(product_id: str = Query(...), user: dict = Depends(_EVIDENCE)) -> dict[str, Any]:
    """一个品牌通常要备齐的资料，现在有没有。"""
    check_product(product_id, user)
    return {"rows": checklist.listing(product_id)}


class AskIn(BaseModel):
    keys: list[str]


@router.post("/checklist")
def post_checklist(a: AskIn, product_id: str = Query(...), user: dict = Depends(_FILL)) -> dict[str, Any]:
    """把没有的记进缺证据清单，一起导出给客户填。"""
    check_product(product_id, user)
    return {"added": checklist.ask(product_id, a.keys, user)}


class OutsideIn(BaseModel):
    product_id: str
    title: str = Field("", max_length=200)
    text: str = Field(min_length=1, max_length=20000)


@router.post("/check")
def post_check(o: OutsideIn, user: dict = Depends(require_role(ADMIN, OPERATOR, EDITOR, FACT_REVIEWER))) -> dict[str, Any]:
    """检查别人写的稿，只看不存。"""
    check_product(o.product_id, user)
    return outside.check(o.product_id, o.title, o.text)


@router.delete("/{draft_id}")
def delete_draft(draft_id: str, product_id: str = Query(...),
                 user: dict = Depends(_DRAFT)) -> dict:
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    if check_doc("content_drafts", live({"draft_id": draft_id, "product_id": own(product_id)}), user):
        cancel_draft(draft_id)
    marked = soft_delete("content_drafts", {"draft_id": draft_id, "product_id": own(product_id)},
                         actor=user, action="delete_draft", target=draft_id)
    return {"ok": marked > 0}


@router.delete("/pending/{pending_id}")
def delete_pending(pending_id: str, product_id: str = Query(...),
                   user: dict = Depends(_PENDING)) -> dict:
    check_product(product_id, user)
    from geo.utils.soft_delete import soft_delete
    marked = soft_delete("pending_facts", {"pending_id": pending_id, "product_id": own(product_id)},
                         actor=user, action="delete_pending_fact", target=pending_id)
    return {"ok": marked > 0}