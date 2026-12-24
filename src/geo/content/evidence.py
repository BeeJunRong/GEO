"""缺证据清单（docs/08 §9）：写稿、改页面、打分时发现缺的事实合成一张表，给客户补，补回来先待确认。"""
from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import uuid
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font
from ..db import col
from ..facts.store import usable
from ..ingest.parsers import UnreadableFile, hidden_text
from ..jobs.store import JobError
from ..utils.product_match import own, product_variants
from ..utils.soft_delete import live, now
from .redlines import RedlineBlocked, blocked

HEAD = ("编号", "需要的资料", "读者为什么要知道", "影响几个问题", "相关的问题", "答案（请填写）", "出处（网址或文件名）")
WIDTHS = (14, 34, 34, 12, 40, 44, 30)
FACT_MAX = 500
_ORDER = {"draft": 0, None: 0, "patch": 1, "acc": 2}  # 影响的问题一样多时，写稿缺的排前面


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text or "")).lower()


def need_key(product_id: str, need: str) -> str:
    """同一个品牌里，名称只差空格、标点、大小写的算同一项。"""
    return "e-" + hashlib.sha256(f"{product_id}|{_plain(need) or need}".encode()).hexdigest()[:12]


def add(product_id: str, entity: str, need: str, why: str = "", *, source: str, gap: dict[str, Any],
        question: str = "", fmt: str = "", site: str = "") -> None:
    """记一项缺的事实。同一个问题、同一稿型已经记过的不重复记。"""
    row = {"product_id": product_id, "key": need_key(product_id, need), "question_id": gap.get("question_id"), "format": fmt, "source": source}
    if col("pending_facts").find_one(live({**row, "status": "pending"})):
        return
    col("pending_facts").insert_one({
        **row, "pending_id": f"pf-{uuid.uuid4().hex[:8]}", "gap_id": gap.get("report_id"), "entity": entity, "need": need, "why": why,
        "missing_desc": (f"{need}：{why}" if why else need)[:300], "question_text": question, "site": site,
        "status": "pending", "created_at": now()})


def known(product_id: str) -> list[str]:
    """已经登记过的名称，定提纲时给模型沿用。"""
    rows = col("pending_facts").find(live({"product_id": product_id, "status": "pending", "source": {"$in": ["draft", "patch"]}}))
    return list(dict.fromkeys(r["need"] for r in rows if r.get("need")))[:30]


def resolve(product_id: str, **which: Any) -> None:
    """重新写或重新改时，上次记的缺项作废，按这次的重新记。"""
    col("pending_facts").update_many(live({"product_id": product_id, "status": "pending", **which}),
                                     {"$set": {"status": "resolved", "resolved_at": now()}})


def listing(product_id: str) -> list[dict[str, Any]]:
    """按缺什么合起来，影响问题多的在前。state：todo 待客户补、wait 待确认、ready 可以重写。"""
    answers: dict[str, list[dict[str, Any]]] = {}
    for f in col("brand_facts").find(live({"product_id": product_id, "evidence_key": {"$exists": True}})):
        answers.setdefault(f["evidence_key"], []).append(f)
    groups: dict[str, dict[str, Any]] = {}
    for r in col("pending_facts").find(live({"product_id": own(product_id), "status": "pending"})).sort("created_at", 1):
        need = r.get("need") or r.get("missing_desc") or ""
        key = need_key(product_id, need)
        mine = answers.get(key, [])
        # 补过、确认过，这次写稿仍然说缺的，要再补，不能一直停在「可以重写」
        done = any(usable(f) and f["created_at"] >= r["created_at"] for f in mine) if r.get("created_at") else False
        if done and r.get("source") in ("acc", "checklist"):
            continue  # 打分时查不到的说法、资料清单里缺的，补上就行，没有稿要重写
        g = groups.setdefault(key, {"key": key, "need": need, "why": "", "source": r.get("source"), "rows": [], "ready": False,
                                    "wait": any(f.get("confirmed") is False for f in mine)})
        g["why"] = g["why"] or r.get("why") or ""
        g["ready"] |= done
        g["rows"].append({**r, "done": done})
    out = []
    for g in groups.values():
        rows, seen = g.pop("rows"), {}
        for r in (r for r in rows if r.get("source") != "checklist"):  # 清单里缺的不是哪个问题引出来的
            seen.setdefault(r.get("question_id") or r.get("gap_id") or r["pending_id"], r)
        ready, wait = g.pop("ready"), g.pop("wait")
        out.append({**g, "state": "wait" if wait else "ready" if ready else "todo", "count": len(seen),
                    "questions": [{"question_id": r.get("question_id"), "text": r.get("question_text") or ""} for r in seen.values()],
                    "pending_ids": [r["pending_id"] for r in rows],
                    "drafts": [{k: r.get(k) for k in ("question_id", "question_text", "gap_id", "format", "site", "source")} for r in rows if r["done"]]})
    return sorted(out, key=lambda g: (-g["count"], _ORDER.get(g["source"], 0)))


# ---- 导出 ----
def export(product_id: str) -> bytes:
    """给客户填的表格，只列还没有人填的。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "缺的资料"
    ws.append(HEAD)
    for g in listing(product_id):
        if g["state"] == "todo":
            ws.append([""] * len(HEAD))
            texts = [q["text"] for q in g["questions"] if q["text"]]
            for cell, value in zip(ws[ws.max_row], (g["key"], g["need"], g["why"], str(g["count"]), "\n".join(texts[:10]), "", "")):
                # 存成文字：= + - @ 开头的不会被表格软件当成公式去算
                cell.value, cell.data_type, cell.quotePrefix = openpyxl.cell.cell.ILLEGAL_CHARACTERS_RE.sub("", value), "s", True
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    for i, (cell, width) in enumerate(zip(ws[1], WIDTHS)):
        cell.font = Font(bold=True)
        ws.column_dimensions[openpyxl.utils.get_column_letter(i + 1)].width = width
    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---- 导入 ----
def _cell(cell: Any) -> str:
    v = cell.value
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    return f"{v:g}" if isinstance(v, float) else str(v).strip()


def _form(path: Path) -> list[tuple[int, str, str, str, bool]]:
    """读客户填好的表：[(第几行, 编号, 答案, 出处, 答案是不是公式)]。"""
    try:
        ws = openpyxl.load_workbook(path).worksheets[0]
        head = [_cell(c) for c in ws[1]]
        at = [head.index(HEAD[i]) for i in (0, 5, 6)]
    except Exception as exc:  # noqa: BLE001  # 不是表格、打不开、或者不是导出的那一份
        raise UnreadableFile("看不懂这个文件，请用这里导出的 xlsx 表格填写，不要改第一行的标题") from exc
    return [(n, _cell(row[at[0]]), _cell(row[at[1]]), _cell(row[at[2]]), row[at[1]].data_type == "f")
            for n, row in enumerate(ws.iter_rows(min_row=2), 2) if any(_cell(row[i]) for i in at)]


def read_answers(path: Path, product_id: str) -> list[dict[str, Any]]:
    """逐条说清楚会怎么处理，不写库。state：new 会导入、dup 已经有了、empty 没填、unknown 编号不认识、bad 不能导入。"""
    form = _form(path)
    if hidden := hidden_text(path):
        raise RedlineBlocked(f"没有导入：表格的 {hidden[0][0]} 有读者看不见的文字「{hidden[0][1][:80]}」，请和客户确认，删掉后重新导入。")
    needs = {need_key(product_id, r["need"]): r["need"] for r in col("pending_facts").find(live({"product_id": own(product_id)})) if r.get("need")}
    needs |= {g["key"]: g["need"] for g in listing(product_id)}
    names = product_variants(col("products").find_one(live({"product_id": product_id})))
    out, seen = [], set()
    for n, key, answer, source, formula in form:
        base = {"line": n, "key": key, "need": needs.get(key, ""), "source": source, "fact": "", "why": ""}
        if key not in needs:
            out.append({**base, "state": "unknown", "why": "编号在清单里找不到，可能是别的品牌的表格，或者编号被改过"})
        elif not answer:
            out.append({**base, "state": "empty", "why": "还没有填"})
        elif formula:
            out.append({**base, "fact": answer, "state": "bad", "why": "答案是公式，请填成文字"})
        else:
            for text in filter(None, (t.strip() for t in answer.splitlines())):
                fact = text if any(w in text for w in names) else f"{names[0]} {base['need']}：{text}"
                hits = blocked(f"{fact}\n{source}")
                state, why = (("bad", hits[0].message) if hits else ("bad", f"一条不要超过 {FACT_MAX} 个字，请分行写") if len(fact) > FACT_MAX
                              else ("dup", "知识库里已经有这一条") if fact in seen or col("brand_facts").find_one(live({"product_id": product_id, "fact": fact}))
                              else ("new", ""))
                seen.add(fact)
                out.append({**base, "fact": fact, "state": state, "why": why})
    return out


def import_answers(path: Path, filename: str, product_id: str, *, confirm: bool) -> dict[str, Any]:
    """confirm 为假只预览。导入的都是待确认，审核员在知识库页确认后才能用。"""
    rows = read_answers(path, product_id)
    new = [r for r in rows if r["state"] == "new"] if confirm else []
    if new:
        entity = product_variants(col("products").find_one(live({"product_id": product_id})))[0]
        col("brand_facts").insert_many([{
            "fact_id": f"f-{uuid.uuid4().hex[:8]}", "product_id": product_id, "entity": entity, "fact": r["fact"], "fact_type": "claim",
            "source_url": r["source"] or f"doc://{filename}#第{r['line']}行", "collected_at": now(), "created_at": now(),
            "conflict_flag": False, "confirmed": False, "input_mode": "evidence_form", "evidence_key": r["key"]} for r in new])
    return {"rows": rows, "counts": dict(Counter(r["state"] for r in rows)), "added": len(new)}


# ---- 重写 ----
def rewrite(product_id: str, keys: list[str], actor: dict[str, Any]) -> dict[str, Any]:
    """资料确认过的，把受影响的问题按原来的稿型和网站重新排队。"""
    from .generator import queue_draft
    ready = [g for g in listing(product_id) if g["key"] in keys and g["state"] == "ready"]
    if not ready:
        raise JobError("这几项还没有确认过的资料，先补资料，再到知识库页确认")
    queued, skipped, seen = [], [], set()
    for d in (d for g in ready for d in g["drafts"]):
        fmt = d["format"] or ("" if d["source"] == "patch" else "qa")  # 早期的记录没有稿型
        if (d["question_id"] or d["gap_id"], fmt) in seen:
            continue
        seen.add((d["question_id"] or d["gap_id"], fmt))
        have = (col("questions").find_one(live({"product_id": own(product_id), "question_id": d["question_id"]})) if d["question_id"]
                else col("gap_reports").find_one(live({"product_id": own(product_id), "report_id": d["gap_id"]})))
        why = ("改页面缺的资料已经有了，到「优化 › 选题」再点一次「改有问题的一段」" if not fmt
               else "对应的问题或者缺口已经删掉了" if not have else "")
        if not why:
            try:
                r = queue_draft(d["gap_id"], fmt, d["site"] or "", product_id=product_id, actor=actor, question_id=d["question_id"])
                why = "" if r["status"] == "queued" else r["message"]
            except JobError as exc:
                why = str(exc)
        if why:
            skipped.append({"question": d["question_text"] or "", "why": why})
        else:
            queued.append(r["draft_id"])
    return {"queued": len(queued), "draft_ids": queued, "skipped": skipped}
