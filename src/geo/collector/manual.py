"""手动导入回答：由人在网页上问完，把回答录进来，存成完整的一轮。docs/27 §8。

表格和页面填的是同一份草稿：一个待确认的 collect_jobs，带 manual 标记，填的内容放在 rows 里。
确认以后和自动采集走同一张任务表，由执行进程存回答、打分、出报表。
"""
from __future__ import annotations

import csv
import io
import re
import uuid
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils.datetime import from_excel
from openpyxl.worksheet.datavalidation import DataValidation

from ..db import col
from ..ingest.parsers import UnreadableFile
from ..jobs import store
from ..jobs.store import JobError
from ..report.sources import PLATFORM_HOSTS
from ..utils.snapshots import MANUAL, finished_rounds, last_started
from ..utils.soft_delete import live
from .answers import Answer
from .platforms import platform_label

MAX_FILE = 10 << 20
MAX_UNZIPPED = 80 << 20
MAX_TEXT = 10 << 20     # 一份草稿里全部内容合计
MAX_ROWS = 2000
MAX_REPEATS = 10
CELL_MAX = 32767        # Excel 一格最多放这么多字
TTL = timedelta(days=7)
CN = timezone(timedelta(hours=8))
SHEET = "回答"
HEAD = ("题目编号", "AI 平台", "题目", "第几次", "回答全文", "引用的网址", "没有网址的原因", "提问时间", "提问人")
WIDTH = (14, 18, 36, 8, 70, 44, 16, 20, 12)
QID, WHERE, QUESTION, REPEAT, TEXT, URLS, WHY, AT, BY = HEAD
REASONS = {"none": "没有引用", "unknown": "没记下来"}
OWN_HOSTS = (*PLATFORM_HOSTS, "chat.deepseek.com", "tongyi.aliyun.com", "tongyi.com", "qianwen.com", "chat.qwen.ai",
             "yiyan.baidu.com", "wenxin.baidu.com", "yuanbao.tencent.com", "kimi.com", "kimi.moonshot.cn")  # 不写整个 baidu.com，百家号是真来源
EXCEL_ERRORS = {"#NAME?", "#VALUE!", "#REF!", "#DIV/0!", "#N/A", "#NUM!", "#NULL!"}
TIME = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:(?:T|\s+|(?<=日))(\d{1,2})[:：](\d{2})(?:[:：](\d{2}))?)?")
GUIDE = (
    "1. 每个问题都新开一个对话再问，不要接着上一题问。",
    "2. 粘贴回答前先双击格子再粘贴，不然会被拆成好几行。回答照原文贴，不改写。",
    "3. 引用的网址：一行一个，只填回答里给出来的。DeepSeek 只填正文里标了出处的。",
    "4. 没有网址时选原因：回答里确实没有，选「没有引用」；有没有不清楚，或者忘了记，选「没记下来」。",
    "5. 提问时间按北京时间写，例如 2026-01-05 14:30。提问人写账号名或内部编号，不写手机号。",
    "6. 没问的行空着就行。不要改题目编号、AI 平台、题目和第几次。",
)


# ---- 下载表格 ----
def _questions(version: str, product_id: str, repeats: int) -> list[dict[str, Any]]:
    qs = store._pick_questions(version, product_id, "standard", None)
    if len(qs) * repeats > MAX_ROWS:
        raise JobError(f"一次最多 {MAX_ROWS} 行，现在有 {len(qs)} 题，请减少每题次数")
    return qs


def template(version: str, platform: str, repeats: int, *, product_id: str) -> bytes:
    """题目已经填好的表格，每题每次一行。先把所有题问一遍，再从头问第二遍，同一题的两次隔开时间。"""
    questions = _questions(version, product_id, repeats)
    if not questions:
        raise JobError("标准库里还没有问题，请先到「题库」确认问题")
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    ws.append(HEAD)
    for n in range(1, repeats + 1):
        for q in questions:
            ws.append([q["question_id"], platform_label(platform), ILLEGAL_CHARACTERS_RE.sub("", q["text"]), n])
    last = ws.max_row
    for row in ws.iter_rows(min_row=2, max_col=len(HEAD)):
        for c in row:
            c.number_format, c.alignment = "@", Alignment(wrap_text=True, vertical="top")
            if isinstance(c.value, str):
                c.data_type, c.quotePrefix = "s", True  # 以等号开头的题目也只当文字
    for i, width in enumerate(WIDTH):
        ws.column_dimensions["ABCDEFGHI"[i]].width = width
        ws.cell(1, i + 1).font = Font(bold=True)
    ws.freeze_panes = "E2"
    pick = DataValidation(type="list", formula1=f'"{",".join(REASONS.values())}"', allow_blank=True)
    ws.add_data_validation(pick)
    pick.add(f"G2:G{last}")
    guide = wb.create_sheet("怎么填")
    guide.column_dimensions["A"].width = 100
    for line in GUIDE:
        guide.append([line])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---- 读传回来的表格 ----
def _clean(text: str) -> str:
    text = text.replace("_x000D_", "").replace("\r\n", "\n").replace("\r", "\n")
    return ILLEGAL_CHARACTERS_RE.sub("", text).encode("utf-8", "ignore").decode("utf-8").strip()


def _plain(v: Any) -> str:
    if isinstance(v, datetime):
        return f"{v:%Y-%m-%d %H:%M:%S}"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return "" if v is None else _clean(str(v))


def _from_xlsx(data: bytes) -> list[list[tuple[Any, str]]]:
    """每格是 (值, 类型)，类型 f 是公式、e 是出错的格子。"""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise UnreadableFile("没有导入：表格解压后太大，请用下载的表格重新填")
    wb = load_workbook(io.BytesIO(data), read_only=True)
    ws = wb[SHEET] if SHEET in wb.sheetnames else wb.worksheets[0]
    return [[(c.value, c.data_type) for c in row] for row in ws.iter_rows(max_row=MAX_ROWS + 2, max_col=30)]


def _from_csv(data: bytes) -> tuple[list[list[tuple[Any, str]]], bool]:
    """(每格的内容, 是不是 GBK)。Excel 存 csv 默认是 GBK。"""
    gbk = False
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text, gbk = data.decode("gb18030"), True
    first = text.split("\n", 1)[0]
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t", key=first.count), strict=True)
    return [[(v, "s") for v in r] for _, r in zip(range(MAX_ROWS + 2), rows)], gbk


def read_file(name: str, data: bytes) -> tuple[list[dict[str, Any]], int, list[str]]:
    """读传回来的表格：(填了内容的行, 每题几次, 提醒)。没填的行不留。"""
    if len(data) > MAX_FILE:
        raise UnreadableFile(f"没有导入：文件超过 {MAX_FILE >> 20} MB，太大了")
    if not data:
        raise UnreadableFile("没有导入：文件是空的")
    ext, gbk = name.lower().rpartition(".")[2], False
    if ext not in ("xlsx", "csv", "txt"):
        raise UnreadableFile("没有导入：只收 xlsx 和 csv，别的格式请另存为 xlsx")
    try:
        if ext == "xlsx":
            table = _from_xlsx(data)
        else:
            table, gbk = _from_csv(data)
    except UnreadableFile:
        raise
    except Exception as exc:  # noqa: BLE001  # 解压、解析、解码各报各的错
        raise UnreadableFile("没有导入：文件打不开，可能已经损坏、加了密码，或者引号不成对。请用下载的表格重新填") from exc
    head = {_plain(v): i for i, (v, _) in reversed(list(enumerate(table[0] if table else [])))}
    if lost := [h for h in HEAD if h not in head]:
        raise UnreadableFile(f"没有导入：缺少「{'」「'.join(lost)}」这几列，请用下载的表格填")
    if len(table) > MAX_ROWS + 1:
        raise UnreadableFile(f"没有导入：超过 {MAX_ROWS} 行，请减少每题次数")

    rows, times = [], [1]
    for line, cells in enumerate(table[1:], 2):
        got = {h: cells[i] if i < len(cells) else (None, "n") for h, i in head.items() if h in HEAD}
        v = {h: "" if kind in "fe" else _plain(x) for h, (x, kind) in got.items()}
        bad = [f"「{h}」是公式或者公式出错了，请改成文字" for h in HEAD if got[h][1] in ("f", "e") or v[h] in EXCEL_ERRORS]
        n = int(v[REPEAT]) if re.fullmatch(r"\d{1,3}", v[REPEAT]) else 0
        times.append(n)
        if not (v[TEXT] or v[URLS] or bad):
            continue
        if len(v[TEXT]) >= CELL_MAX:
            bad.append(f"回答到了 Excel 一格的上限（{CELL_MAX} 字），多半被截断了，请在页面上重新粘贴")
        if isinstance(got[AT][0], (int, float)) and 40000 < got[AT][0] < 80000:  # 格子没设成时间格式，读出来是天数
            v[AT] = _plain(from_excel(got[AT][0]))
        why = next((k for k, text in REASONS.items() if text == v[WHY]), v[WHY])
        rows.append({"key": f"L{line}", "line": line, "question_id": v[QID], "platform": v[WHERE], "question": v[QUESTION],
                     "repeat": n, "text": v[TEXT], "urls": v[URLS],
                     "no_urls": why, "asked_at": v[AT], "asked_by": v[BY], "bad": bad})
    marks = sum("?" in r["text"] for r in rows) if gbk else 0
    notes = [f"这个文件是 GBK 编码，存不了表情等字符，会变成问号。有 {marks} 条回答里有问号，请看一眼，不对的话存成 xlsx 再传"] if marks else []
    return rows, min(max(times), MAX_REPEATS), notes


# ---- 检查 ----
def asked_time(text: str) -> datetime:
    """提问时间，按北京时间读，返回 UTC。"""
    m = TIME.fullmatch(text.strip())
    if not m:
        raise ValueError("提问时间要写成 2026-01-05 14:30 这样")
    try:
        at = datetime(*(int(x or 0) for x in m.groups()), tzinfo=CN).astimezone(timezone.utc)
    except ValueError:
        raise ValueError("提问时间不对，没有这个日期或钟点") from None
    if at > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise ValueError("提问时间还没到，请检查日期")
    if at.year < 2023:
        raise ValueError("提问时间太早了，请检查日期")
    return at


def split_urls(text: str) -> list[str]:
    """一行一个，也认空格和中文标点。英文逗号可能就在网址里，后面跟着新网址时才当分隔。"""
    parts = re.split(r"[\s，、；]+|[,;](?=https?://)", text, flags=re.I)
    return list(dict.fromkeys(u for p in parts if (u := p.strip("<>\"'“”,;。"))))


def _host(url: str) -> str:
    """http、https 网址的域名；别的都返回空。"""
    try:
        u = urlsplit(url)
        return (u.hostname or "").lower() if u.scheme.lower() in ("http", "https") and len(url) <= 2000 else ""
    except ValueError:
        return ""


def _own(host: str) -> bool:
    return any(host == h or host.endswith("." + h) for h in OWN_HOSTS)


def _sources(row: dict[str, Any]) -> tuple[list[str], str, list[str]]:
    """(引用的网址, ok 或 unavailable, 问题)。"""
    urls, why = split_urls(row["urls"]), row["no_urls"]
    if wrong := [u for u in urls if "." not in _host(u)]:
        return [], "", [f"网址要以 http:// 或 https:// 开头，一行一个：{wrong[0][:80]}"]
    kept = [u for u in urls if not _own(_host(u))]
    if kept:
        return kept, "ok", ["填了引用的网址，又选了没有网址的原因，请去掉一个"] if why else []
    if why not in REASONS:
        only = "只有 AI 平台自己的链接，不算引用；" if urls else ""
        return [], "", [f"{only}没有填引用的网址，要选「没有引用」或者「没记下来」"]
    return [], "ok" if why == "none" else "unavailable", []


def _stored(scope: dict[str, Any]) -> dict[tuple, int]:
    """采完的轮次里已经有的回答：(题, 回答, 提问时间) -> 第几轮。"""
    done = finished_rounds(scope["question_set_version"], scope["platform"], scope["product_id"])
    return {(s["question_id"], s.get("raw_answer_full"), s["collected_at"].replace(tzinfo=timezone.utc)): s["collect_round"]
            for s in col("eval_snapshots").find(live({**scope, "collect_round": {"$in": done}, "collect_method": MANUAL}))}


def _check(job: dict[str, Any]) -> tuple[dict[str, Any], dict[tuple[str, int], dict[str, Any]]]:
    """(给页面看的检查结果, 可以入库的回答)。每次都重新查，不用存着的结果。"""
    texts = {q["question_id"]: q["text"] for q in job["questions"]}
    repeats, rows = job["repeats"], job["rows"]
    here = platform_label(job["platform"])
    stored = _stored({k: job[k] for k in ("question_set_version", "platform", "product_id")})
    last, began, ended = last_started(job["question_set_version"], job["platform"], job["product_id"]) or (0, None, None)
    same: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        same[r["question_id"], r["repeat"]].append(r)

    ready, shown = {}, []
    for r in rows:
        qid, n, problems = r["question_id"], r["repeat"], list(r["bad"])
        if not qid:
            problems.append("没有题目编号。可能是粘贴回答时没有先双击格子，回答被拆成了好几行")
        elif qid not in texts:
            problems.append(f"题库里没有编号 {qid[:40]} 的题")
        elif r["question"] and "".join(r["question"].split()) != "".join(ILLEGAL_CHARACTERS_RE.sub("", texts[qid]).split()):
            problems.append("题目和题库里的不一样，请重新下载表格")
        if r["platform"] and r["platform"] != here:
            problems.append(f"这是「{r['platform'][:40]}」的表格，现在选的是「{here}」")
        if qid and not 1 <= n <= repeats:
            problems.append(f"第几次要在 1 到 {repeats} 之间")
        if qid and len(same[qid, n]) > 1:
            others = "、".join(f"第 {x['line']} 行" if x["line"] else "页面上填的" for x in same[qid, n] if x is not r)
            problems.append(f"同一题同一次填了不止一条，另一条是{others}")
        if not r["text"] and not r["bad"]:
            problems.append("没有填回答全文")
        urls, status, wrong = _sources(r)
        problems += wrong
        at = None
        try:
            at = asked_time(r["asked_at"])
        except ValueError as exc:
            problems.append(str(exc))
        if not r["asked_by"]:
            problems.append("没有填提问人")
        if at and (old := stored.get((qid, r["text"], at))):
            problems.append(f"第 {old} 轮里已经有一模一样的回答，不用再导")
        elif at and began and at < began:  # 编号要按时间先后排，不然复测对比会把前后弄反
            problems.append(f"提问时间比第 {last} 轮还早（那一轮从 {began.astimezone(CN):%Y-%m-%d %H:%M} 开始问）。轮次按时间先后排，不能再补更早的回答")
        if not problems:
            ready[qid, n] = {"text": r["text"], "cited_urls": urls, "cited_urls_status": status, "collected_at": at, "asked_by": r["asked_by"]}
        shown.append({**{k: r[k] for k in ("key", "line", "question_id", "repeat", "text", "urls", "no_urls", "asked_at", "asked_by")},
                      "question": texts.get(qid) or r["question"], "problems": problems})

    twice = [qid for (qid, _), n in Counter((r["question_id"], r["text"]) for r in rows if r["text"]).items() if n > 1 and qid in texts]
    notes = [*job["notes"], *(f"「{texts[q][:40]}」有两次以上的回答一字不差，请看一眼是不是贴重了" for q in twice)]
    if mixed := sum(a["collected_at"] < ended for a in ready.values()) if ended else 0:
        notes.append(f"有 {mixed} 条是第 {last} 轮还没问完时问的，两轮的时间交叉，比前后变化时不准")
    missing = [{"question_id": q, "question": t, "repeat": n} for q, t in texts.items() for n in range(1, repeats + 1) if not same.get((q, n))]
    return {"job_id": job["job_id"], "rev": job["rev"], "version": job["question_set_version"], "platform": job["platform"],
            "platform_label": here, "repeats": repeats, "questions": job["questions"], "total": len(texts) * repeats,
            "filled": len(ready), "missing": missing, "problems": sum(bool(r["problems"]) for r in shown),
            "notes": notes, "rows": sorted(shown, key=lambda r: not r["problems"])}, ready


# ---- 草稿 ----
def _mine(version: str, platform: str, product_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """这个人还没确认的草稿。正在确认的已经占了 open_key，不能再改。"""
    return {"question_set_version": version, "platform": platform, "product_id": product_id, "manual": True,
            "status": "pending", "open_key": None, "drafted_by": user["username"]}


def _size_ok(rows: list[dict[str, Any]]) -> None:
    if len(rows) > MAX_ROWS or sum(len(str(v).encode()) for r in rows for v in r.values()) > MAX_TEXT:
        raise UnreadableFile(f"没有保存：内容超过 {MAX_TEXT >> 20} MB 或 {MAX_ROWS} 行")


def _new(mine: dict[str, Any], repeats: int, rows: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    questions = _questions(mine["question_set_version"], mine["product_id"], repeats)
    return {**mine, "job_id": f"cj-{uuid.uuid4().hex[:10]}", "scope": "standard", "repeats": repeats, "collect_round": None,
            "questions": questions, "total": len(questions) * repeats, "asked": 0, "failed_asks": 0, "consecutive_failures": 0,
            "rev": 1, "rows": rows, "notes": notes, "created_at": store._now(), "expires_at": store._now() + TTL}


def _insert(job: dict[str, Any]) -> None:
    store.ensure_indexes()
    col("collect_jobs").insert_one({k: v for k, v in job.items() if k != "open_key"})  # 这个字段有唯一索引，占名额时才写


def upload(version: str, platform: str, name: str, data: bytes, *, product_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """传回来的表格换掉原来的草稿，返回检查结果。"""
    rows, repeats, notes = read_file(name, data)
    _size_ok(rows)
    mine = _mine(version, platform, product_id, user)
    job = _new(mine, repeats, rows, notes)
    old = [j["_id"] for j in col("collect_jobs").find(mine, {"_id": 1})]
    _insert(job)
    col("collect_jobs").delete_many({**mine, "_id": {"$in": old}})
    return _check(job)[0]


def draft(version: str, platform: str, repeats: int, *, product_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """自己的草稿和检查结果；没有草稿时是一份空的，job_id 为 None。题库改过的，跟着换成现在的题。"""
    mine = _mine(version, platform, product_id, user)
    job = next(iter(col("collect_jobs").find(mine).sort("created_at", -1).limit(1)), None)
    if not job:
        return _check({**_new(mine, repeats, [], []), "job_id": None, "rev": 0})[0]
    if job["questions"] != _questions(version, product_id, job["repeats"]):
        return save(version, platform, job["repeats"], [], [], product_id=product_id, user=user)
    return _check(job)[0]


def save(version: str, platform: str, repeats: int, changed: list[dict[str, Any]], drop: list[str], *,
         product_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """在页面上填或改几行、去掉几行，返回检查结果。行按 key 认，没有 key 的按题和次。"""
    fresh = [{**{k: _clean(r[k]) for k in ("question_id", "text", "urls", "asked_at", "asked_by")}, "no_urls": r["no_urls"], "repeat": r["repeat"],
              "key": r.get("key") or f"{r['question_id']}:{r['repeat']}", "line": None, "platform": "", "question": "", "bad": []} for r in changed]
    gone = {*drop, *(r["key"] for r in fresh)}
    mine = _mine(version, platform, product_id, user)
    for _ in range(5):  # 两个页面同时存时，重新读一遍再合进去
        job = next(iter(col("collect_jobs").find(mine).sort("created_at", -1).limit(1)), None)
        rows = [r for r in (job or {}).get("rows", []) if r["key"] not in gone] + fresh
        _size_ok(rows)
        new = _new(mine, repeats, rows, (job or {}).get("notes", []))
        if not job:
            _insert(new)
            return _check(new)[0]
        change = {k: new[k] for k in ("repeats", "questions", "total", "rows", "expires_at")} | {"rev": job["rev"] + 1}
        if col("collect_jobs").update_one({**mine, "job_id": job["job_id"], "rev": job["rev"]}, {"$set": change}).matched_count:
            return _check({**job, **change})[0]
    raise JobError("这份草稿刚被改过，请刷新后再存")


def confirm(job: dict[str, Any], rev: int, user: dict[str, Any]) -> dict[str, Any]:
    """确认导入：没有问题的才排队，编号是新的一轮。没填的按没采到处理。"""
    if job["status"] != "pending" or job.get("open_key"):
        raise JobError("这份草稿已经导入过了")
    if job["rev"] != rev:
        raise JobError("内容改过了，请重新看一遍检查结果再确认")
    if job["questions"] != _questions(job["question_set_version"], job["product_id"], job["repeats"]):
        raise JobError("题库刚改过，请刷新页面，重新看一遍检查结果再确认")
    view, ready = _check(job)
    if view["problems"]:
        raise JobError(f"还有 {view['problems']} 行有问题，改好才能导入")
    if not ready:
        raise JobError("一条回答都没有填，不能导入")
    return store.confirm(job["job_id"], user, answers=ready, rev=rev)


# ---- 执行进程用 ----
def to_answer(task: dict[str, Any], imported_by: str | None) -> Answer:
    """任务里填好的回答。这里不提问。"""
    a = task["answer"]
    return Answer(a["text"], "未验证", a["cited_urls"], cited_urls_status=a["cited_urls_status"],
                  manual={"collected_at": a["collected_at"], "asked_by": a["asked_by"],
                          "imported_by": imported_by, "imported_at": datetime.now(timezone.utc)})
