"""日报、周报、月报：这段时间做了什么，AI 那边变了没有。docs/31 §4.1。

和客户版报表一样先出草稿，管理员审核通过客户才看得到。数都从回答和记录里算，不用模型；想说的话和下期打算由人写。
各家 AI 分开写，不合成一个数。两次测量的可能范围有重叠，就写「看不出变化」。
"""
from __future__ import annotations

import html
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from ..collector.platforms import PLATFORMS, platform_label
from ..db import col
from ..jobs.quota import BEIJING
from ..publish.records import registered
from ..utils.product_match import product_name
from ..utils.snapshots import finished_rounds
from ..utils.soft_delete import audit, live
from ..utils.stats import percent, wilson
from . import generator
from .client import CSS
from .metrics import common_rows, round_metrics

KINDS = {"day": "日报", "week": "周报", "month": "月报"}
VERSION = "formal"
TEXT_MAX, TOP = 1000, 10


def span(kind: str, day: date) -> tuple[date, date]:
    """这一天所在的那一期：[第一天, 最后一天]。周从周一算起。"""
    if kind == "day":
        return day, day
    if kind == "week":
        first = day - timedelta(days=day.weekday())
        return first, first + timedelta(days=6)
    first = day.replace(day=1)
    return first, (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _bounds(first: date, last: date) -> tuple[datetime, datetime]:
    """换成 UTC 的 [开始, 结束)。"""
    return tuple(datetime.combine(d, time(), BEIJING).astimezone(timezone.utc) for d in (first, last + timedelta(days=1)))


def day_text(first: date, last: date) -> str:
    end = "" if first == last else f"至{last.day}日" if (first.year, first.month) == (last.year, last.month) else f"至{last.month}月{last.day}日"
    return f"{first.year}年{first.month}月{first.day}日{end}"


def _count(m: dict[str, Any], ids: set[str]) -> dict[str, Any]:
    k, n = (sum(v[i] for q, v in m["questions"].items() if q in ids) for i in (0, 1))
    return {"k": k, "n": n, "round": m["collect_round"]}


def compare(platform: str, product_id: str, start: datetime, end: datetime) -> dict[str, Any] | None:
    """这段时间最后问完的一轮，和这段时间以前最后的一轮比，只比两轮都问了的问题。这段时间没测过返回 None。"""
    rounds = [m for r in finished_rounds(VERSION, platform, product_id) if (m := round_metrics(VERSION, platform, r, product_id))["ended_at"]]
    cur = next((m for m in reversed(rounds) if start <= _utc(m["ended_at"]) < end), None)
    if not cur or not cur["mention"]["n"]:
        return None
    base = next((m for m in reversed(rounds) if _utc(m["ended_at"]) < start and m["mention"]["n"]), None)
    now, was, both = _count(cur, set(cur["questions"])), None, None
    change = "first"
    if base:
        rows = common_rows(VERSION, platform, product_id, [base["collect_round"], cur["collect_round"]])[cur["collect_round"]]  # 改过问法的不比
        common = {r["snapshot"]["question_id"] for r in rows}
        was, both = _count(base, common), _count(cur, common)
        change = "none"
        if (a := wilson(was["k"], was["n"])) and (b := wilson(both["k"], both["n"])):
            change = "up" if b[0] > a[1] else "down" if b[1] < a[0] else "flat"
    return {"platform": platform, "label": platform_label(platform), "manual": cur["manual"], "now": now, "was": was, "common": both, "change": change,
            "questions": cur["questions"]}


def facts_of(product_id: str, first: date, last: date) -> dict[str, Any]:
    """这一期里能数出来的事。"""
    start, end = _bounds(first, last)
    during = {"$gte": start, "$lt": end}
    mine = {"product_id": product_id}
    rates = [r for p in PLATFORMS if (r := compare(p, product_id, start, end))]
    missed: dict[str, int] = {}
    hit: set[str] = set()
    for r in rates:
        for qid, (k, n) in r["questions"].items():
            missed[qid] = missed.get(qid, 0) + n
            if k:
                hit.add(qid)
    texts = {q["question_id"]: q.get("text") or "" for q in col("questions").find(
        live({**mine, "question_set_version": VERSION, "is_control": {"$ne": True}, "question_id": {"$in": [q for q in missed if q not in hit]}}))}
    posts = list(col("publish_records").find(registered({**mine, "published_at": during})).sort("published_at", 1))
    titles = {d["draft_id"]: d.get("title") for d in col("content_drafts").find({"draft_id": {"$in": [p.get("draft_id") for p in posts]}}, {"draft_id": 1, "title": 1})}
    return {
        "rates": [{k: v for k, v in r.items() if k != "questions"} for r in rates],
        "missed": [texts[q] for q in sorted(texts, key=lambda q: (-missed[q], q)) if texts[q]],
        "posts": [{"title": titles.get(p.get("draft_id")) or p.get("title") or "没有标题", "channel": p.get("channel") or "", "url": p["published_url"]} for p in posts],
        "drafts": col("content_drafts").count_documents(live({**mine, "status": "approved", "created_at": during})),
        "facts": col("brand_facts").count_documents(live({**mine, "confirmed": True, "created_at": during})),
        "replies": col("comments").count_documents({**mine, "sent_at": during}),
    }


CHANGE = {"up": "变高了", "down": "变低了", "flat": "看不出变化", "first": "第一次测", "none": "两次问的问题不一样，没法比"}


def _headline(f: dict[str, Any], kind: str) -> str:
    up, down = ("、".join(r["label"] for r in f["rates"] if r["change"] == c) for c in ("up", "down"))
    said = "，".join(filter(None, [f"{up}提到我们的比例变高了" if up else "", f"{down}变低了" if down else ""]))
    if not said:
        said = "AI 提到我们的比例还看不出变化" if any(r["change"] == "flat" for r in f["rates"]) else "测了一轮，作为以后比较的起点" if f["rates"] else "这段时间没有重新测"
    return f"{said}；{'今天' if kind == 'day' else '这一期'}发出去 {len(f['posts'])} 篇。" if f["posts"] else f"{said}。"


def _paragraphs(text: str) -> str:
    return "".join(f"<p>{html.escape(line)}</p>" for line in text.splitlines() if line.strip())


def render(f: dict[str, Any], *, brand: str, kind: str, first: date, last: date, note: str, plan: str) -> str:
    e = html.escape
    title = f"{e(brand)} · AI 可见度{KINDS[kind]}"

    def cell(x: dict[str, Any] | None) -> str:
        return f"{percent(x['k'], x['n'])}<div class='note'>{x['n']} 个回答里 {x['k']} 个</div>" if x and x["n"] else "—"

    rows = "".join(
        f"<tr><td>{e(r['label'])}{'<div class=note>人工录入</div>' if r['manual'] else ''}</td><td class='num'>{cell(r['was'])}</td>"
        f"<td class='num'>{cell(r['common'] if r['common'] and r['common']['n'] else r['now'])}</td><td>{CHANGE[r['change']]}</td></tr>" for r in f["rates"])
    rates = (f"<table><tr><th>AI 平台</th><th>上一次</th><th>这一次</th><th>变化</th></tr>{rows}</table>"
             "<p class='note'>只算问题里没写品牌名的回答，两次都问过的问题才放在一起比。每家 AI 分开看，不能相加。"
             "AI 每次回答不完全一样，差得不够多时，写「看不出变化」。</p>") if rows else "<p>这段时间没有重新问 AI，所以没有新的数字。</p>"
    posts = "".join(f"<li>{e(p['title'])}（{e(p['channel'])}）<div class='note'>{e(p['url'])}</div></li>" for p in f["posts"][:TOP])
    more = f"<p class='note'>共 {len(f['posts'])} 篇，只列前 {TOP} 篇。</p>" if len(f["posts"]) > TOP else ""
    done = "，".join(f"{what} {n} {unit}" for what, n, unit in (("写好稿件", f["drafts"], "篇"), ("发出去", len(f["posts"]), "篇"), ("确认产品资料", f["facts"], "条"), ("回复评论", f["replies"], "条")) if n)
    missed = "".join(f"<li>{e(q)}</li>" for q in f["missed"][:TOP])
    parts = [
        f"<section class='keep'><h2>想说的话</h2>{_paragraphs(note)}</section>" if note else "",
        f"<section><h2>AI 有没有提到我们</h2>{rates}</section>",
        f"<section><h2>做了什么</h2><p>{done or '没有要写的。'}{'。' if done else ''}</p>{f'<ul>{posts}</ul>' if posts else ''}{more}</section>",
        f"<section><h2>AI 还没提到我们的问题</h2><ul>{missed}</ul><p class='note'>共 {len(f['missed'])} 个，这一次每家 AI 的回答里都没有提到。</p></section>" if missed else "",
        f"<section class='keep'><h2>接下来做什么</h2>{_paragraphs(plan)}</section>" if plan else "",
        "<section><h2>说明</h2><ul><li>「提到」是指回答里出现了我们的名字，不管是夸还是批评。</li><li>AI 会不断更新，回答也可能受账号和地区影响。这里只说明这段时间的情况，不构成效果承诺。</li></ul></section>",
    ]
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{CSS}</style></head><body><main>
<div class="brand">{title}</div>
<div class="meta">{day_text(first, last)}</div>
<h1>{e(_headline(f, kind))}</h1>
{''.join(parts)}
</main></body></html>"""


def start_of(kind: str, day: date, product_id: str) -> dict[str, Any]:
    """填写前先给人看：是哪几天、有几件能写的，下期打算先用排好的任务打个底。"""
    first, last = span(kind, day)
    nxt = span(kind, last + timedelta(days=1))
    due = col("tasks").find(live({"product_id": product_id, "status": {"$in": ["todo", "doing"]}, "due": {"$lte": nxt[1].isoformat(), "$ne": None}})).sort("due", 1)
    f = facts_of(product_id, first, last)
    return {"title": KINDS[kind], "days": day_text(first, last), "first": first.isoformat(), "last": last.isoformat(), "plan": "\n".join(t["title"] for t in due),
            "platforms": len(f["rates"]), "posts": len(f["posts"]), "headline": _headline(f, kind)}


def generate(product_id: str, kind: str, day: date, *, note: str = "", plan: str = "", actor: dict[str, Any] | None = None) -> dict[str, Any]:
    """出一份，状态是草稿。同一期可以出好几份，都留着。"""
    first, last = span(kind, day)
    if first > datetime.now(BEIJING).date():
        raise ValueError("这一期还没有开始")
    brand = product_name(product_id)
    f = facts_of(product_id, first, last)
    page = render(f, brand=brand, kind=kind, first=first, last=last, note=note.strip()[:TEXT_MAX], plan=plan.strip()[:TEXT_MAX])
    generator.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = generator.new_run_id(f"{kind}-report")
    path = generator.REPORT_DIR / f"{run_id}.html"
    path.write_text(page, encoding="utf-8")
    col("report_runs").insert_one({
        "run_id": run_id, "audience": "client", "review": {"status": "draft", "by": None, "at": None, "note": ""},
        "period": {"kind": kind, "first": first.isoformat(), "last": last.isoformat()}, "headline": _headline(f, kind),
        "question_set_version": VERSION, "platform": None, "language": "zh", "brand": brand, "html_path": str(path), "pdf_path": None,
        "product_id": product_id, "created_by": (actor or {}).get("username") or "系统", "created_at": datetime.now(timezone.utc)})
    audit("create_period_report", actor=actor, target=run_id, detail={"product_id": product_id, "kind": kind, "first": first.isoformat()})
    return {"run_id": run_id}


def listing(query: dict[str, Any]) -> list[dict[str, Any]]:
    docs = col("report_runs").find(live({**query, "period": {"$ne": None}})).sort("created_at", -1)
    return [{"run_id": d["run_id"], "title": KINDS[d["period"]["kind"]], "kind": d["period"]["kind"], "headline": d.get("headline") or "",
             "days": day_text(date.fromisoformat(d["period"]["first"]), date.fromisoformat(d["period"]["last"])),
             "created_by": d.get("created_by"), "created_at": str(d["created_at"]), "review": d["review"]} for d in docs]
