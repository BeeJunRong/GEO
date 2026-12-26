"""定时计划：到点自动问一轮 AI，出好日报、周报、月报的草稿，或者排几篇新稿。docs/31 §5.1。

没有另装定时软件：执行进程每半分钟看一次，到点就往现有的队列里建任务。限额、费用上限、暂停的规矩都和人点的一样。
开几个执行进程都只会做一次：先把下次时间改掉的那个进程才去做。
"""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument

from .. import notify
from ..alerts import send_alert
from ..collector.platforms import AUTO, platform_label
from ..content import hubs, stale
from ..content.formats import FORMATS
from ..db import col
from ..report import period
from ..utils.soft_delete import audit, live, soft_delete
from ..work import batch, leads
from . import store
from .estimate import estimate
from .quota import BEIJING
from .store import JobError

KINDS = ("collect", "report", "write")
EVERY = {"day": "每天", "week": "每周", "month": "每月"}
MAX_PLANS = 12       # 一个品牌最多几个，免得把次数都占光
REMIND_HOUR = 9      # 每天几点提醒任务到期
LOOK_EVERY_S = 30
RETRY = timedelta(minutes=30)  # 前一个采集没结束时，过多久再来看
WHO = {"username": "定时计划", "role": "system"}
_looked = 0.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def next_time(every: str, hour: int, day: int, after: datetime) -> datetime:
    """after 之后的下一次。day：每周是星期几（0 是周一），每月是几号（1–28）。时间按北京时间算，返回 UTC。"""
    at = after.astimezone(BEIJING).replace(hour=hour, minute=0, second=0, microsecond=0)
    if every == "week":
        at += timedelta(days=(day - at.weekday()) % 7)
    if every == "month":
        at = at.replace(day=day)
    if at <= after:
        at = ((at.replace(day=1) + timedelta(days=32)).replace(day=day) if every == "month" else at + timedelta(days=7 if every == "week" else 1))
    return at.astimezone(timezone.utc)


def _when(p: dict[str, Any]) -> str:
    day = {"day": "", "week": f"周{'一二三四五六日'[p['at_day'] % 7]}", "month": f"{p['at_day']} 号"}[p["every"]]
    return f"{EVERY[p['every']]}{day} {p['hour']} 点"


def create(product_id: str, b: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    kind, every = b["kind"], b["every"]
    day = b.get("at_day") or 0
    if every == "week" and not 0 <= day <= 6 or every == "month" and not 1 <= day <= 28:
        raise ValueError("每周要选星期几，每月要选 1 到 28 号")
    what = {}
    if kind == "collect":
        if b.get("platform") not in AUTO:
            raise ValueError("这个平台不能自动采集")
        what = {k: b[k] for k in ("platform", "scope", "repeats")}
    if kind == "write":
        if b.get("format") not in FORMATS or not 1 <= (b.get("count") or 0) <= batch.PER_PLAN:
            raise ValueError(f"要选写哪种稿，每次 1 到 {batch.PER_PLAN} 篇")
        what = {k: b[k] for k in ("format", "count")}
    mine = {"product_id": product_id}
    if col("schedules").count_documents(live(mine)) >= MAX_PLANS:
        raise JobError(f"一个品牌最多 {MAX_PLANS} 个计划，请先删掉不用的")
    same, name = {"collect": lambda: ({"platform": b["platform"], "every": every}, f"{platform_label(b['platform'])}已经有{EVERY[every]}的计划了，请先删掉它"),
                  "report": lambda: ({"every": every}, f"{period.KINDS[every]}已经有一个计划了"),
                  "write": lambda: ({"format": b["format"]}, f"「{FORMATS[b['format']].label}」已经有一个计划了，请先删掉它")}[kind]()
    if col("schedules").find_one(live({**mine, "kind": kind, **same})):
        raise JobError(name)
    doc = {"schedule_id": f"sc-{uuid.uuid4().hex[:8]}", **mine, "kind": kind, "every": every, "at_day": day if every != "day" else 0, "hour": b["hour"], **what,
           "on": True, "next_at": next_time(every, b["hour"], day, _now()), "last": None, "created_by": user.get("username"), "created_at": _now()}
    col("schedules").insert_one(doc)
    audit("schedule_added", actor=user, target=doc["schedule_id"], detail={"product_id": product_id, "kind": kind, "when": _when(doc), **what})
    return view(doc)


def switch(plan: dict[str, Any], on: bool, user: dict[str, Any]) -> dict[str, Any]:
    """打开时从现在算下一次：关着的时候错过的不补。"""
    new = {"on": on, "next_at": next_time(plan["every"], plan["hour"], plan["at_day"], _now()) if on else None}
    col("schedules").update_one({"schedule_id": plan["schedule_id"]}, {"$set": new})
    audit("schedule_on" if on else "schedule_off", actor=user, target=plan["schedule_id"])
    return view({**plan, **new})


def remove(plan: dict[str, Any], user: dict[str, Any]) -> None:
    soft_delete("schedules", {"schedule_id": plan["schedule_id"]}, actor=user, action="delete_schedule", target=plan["schedule_id"])


def _title(p: dict[str, Any]) -> str:
    if p["kind"] == "write":
        return f"{FORMATS[p['format']].label}，每次 {p['count']} 篇"
    return platform_label(p["platform"]) if p["kind"] == "collect" else period.KINDS[p["every"]]


def view(p: dict[str, Any]) -> dict[str, Any]:
    last = p.get("last")
    return {**{k: p.get(k) for k in ("schedule_id", "kind", "on", "platform", "scope", "repeats", "created_by")}, "when": _when(p),
            "title": _title(p),
            "next_at": str(p["next_at"]) if p.get("next_at") else None, "last": {**last, "at": str(last["at"])} if last else None}


def listing(product_id: str, kind: str) -> list[dict[str, Any]]:
    return [view(p) for p in col("schedules").find(live({"product_id": product_id, "kind": kind})).sort("created_at", 1)]


# ---- 到点了 ----
def _week_of(at: datetime) -> tuple[datetime, datetime]:
    """这个时间所在的自然周（北京时间周一零点起），[开始, 结束)。"""
    day = at.replace(tzinfo=at.tzinfo or timezone.utc).astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    first = day - timedelta(days=day.weekday())
    return first, first + timedelta(days=7)


def _monthly_replaces(p: dict[str, Any]) -> bool:
    """这一周有没有全量来代替重点题：还没到点的算，已经做成的算；没做成的、被取消的、计划建晚了的都不算。"""
    if p["every"] != "week" or p["scope"] != "priority":
        return False
    monthly = col("schedules").find_one(live({
        "product_id": p["product_id"], "platform": p["platform"], "kind": "collect",
        "on": True, "every": "month", "scope": "standard",
    }))
    if not monthly:
        return False
    def utc(at: datetime) -> datetime:
        return at.replace(tzinfo=at.tzinfo or timezone.utc)
    first, end = _week_of(max(utc(p["next_at"]), _now()))  # 停机错过的，按补做的这一周算
    if utc(monthly["next_at"]) < end:
        return True
    last = monthly.get("last") or {}
    if not last.get("ok") or not first <= utc(last["at"]) < end:
        return False
    return not _came_to_nothing(last.get("job_id"))


def _came_to_nothing(job_id: str | None) -> bool:
    """这次采集有没有白开始：被取消了，或者结束时一条回答都没有。回答采到了、只是打分没做完的不算，重新打分就行。"""
    job = col("collect_jobs").find_one({"job_id": job_id}) if job_id else None
    if not job or job["status"] in store.OPEN:
        return False
    return job["status"] == "cancelled" or job["status"] == "failed" and not col("collect_tasks").find_one({"job_id": job_id, "status": "done"})


def _wake_priority(p: dict[str, Any]) -> None:
    """全量没有做成：这一周因为它跳过的重点题，现在补上，免得一整周没有数。"""
    if p["kind"] != "collect" or p["every"] != "month" or p["scope"] != "standard":
        return
    first, end = _week_of(_now())
    col("schedules").update_many(live({
        "product_id": p["product_id"], "platform": p["platform"], "kind": "collect", "on": True, "every": "week", "scope": "priority",
        "last.skipped": True, "last.at": {"$gte": first.astimezone(timezone.utc), "$lt": end.astimezone(timezone.utc)}}),
        {"$set": {"next_at": _now(), "last.skipped": False}})  # 一起改掉「跳过」，几个执行进程同时看到也只补一次


def _check_full_rounds() -> None:
    """全量开始时好好的，后来被取消或者一条都没采到：也要把这一周的重点题补上。补过就不再是「跳过」，不会补两次。"""
    first, end = _week_of(_now())
    for p in col("schedules").find(live({"kind": "collect", "on": True, "every": "month", "scope": "standard", "last.ok": True,
                                         "last.at": {"$gte": first.astimezone(timezone.utc), "$lt": end.astimezone(timezone.utc)}})):
        if _came_to_nothing(p["last"].get("job_id")):
            _wake_priority(p)


def _collect(p: dict[str, Any]) -> dict[str, Any]:
    if _monthly_replaces(p):
        return {"text": "本周有每月全量计划，跳过重点采集", "skipped": True}
    if store.open_job(p["product_id"], p["platform"]):
        raise JobError("上一个采集还没结束")
    draft = store.create_draft("formal", p["platform"], product_id=p["product_id"], scope=p["scope"], repeats=p["repeats"])
    if problems := estimate(draft)["problems"]:
        raise JobError("；".join(problems))
    job = store.confirm(draft["job_id"], WHO)
    return {"text": f"开始问了，第 {job['collect_round']} 轮，共 {job['total']} 次", "job_id": job["job_id"]}


def _report(p: dict[str, Any]) -> dict[str, Any]:
    """出上一期的：周一早上出的是上周的周报。"""
    first, _ = period.span(p["every"], _now().astimezone(BEIJING).date())
    last_day: date = first - timedelta(days=1)
    start = period.start_of(p["every"], last_day, p["product_id"])
    period.generate(p["product_id"], p["every"], last_day, plan=start["plan"], actor=WHO)
    notify.send("report_ready", "有报告草稿等审核", "到「报告 › 日周月报」看一遍，管理员通过后客户才看得到")
    return {"text": f"草稿出好了：{start['days']}"}


def _write(p: dict[str, Any]) -> dict[str, Any]:
    """只排队，写出来的是草稿。"""
    got = batch.write_next(p["product_id"], p["format"], p["count"], WHO)
    if got["queued"]:
        notify.send("drafts_queued", f"定时写稿排了 {len(got['queued'])} 篇", "写好以后到「优化 › 稿件」审核，两项都通过才能发")
    return {"text": got["text"]}


def _wait(p: dict[str, Any]) -> None:
    """同一个平台一次只能采一个。前面的没结束就过一会儿再来，不能把这一次丢掉：每月的丢了要再等一个月。"""
    again = min(next_time(p["every"], p["hour"], p["at_day"], _now()), _now() + RETRY)
    col("schedules").update_one({"schedule_id": p["schedule_id"], "on": True}, {"$set": {
        "next_at": again, "last": {"at": _now(), "ok": False, "waiting": True, "text": "上一个采集还没结束，等它结束后自动开始"}}})
    if not (p.get("last") or {}).get("waiting"):
        send_alert("collect_failed", f"{platform_label(p['platform'])}定时采集在等上一个采集结束（{p['schedule_id']}）", "上一个如果暂停了，要有人点继续或者取消")


def _run(p: dict[str, Any]) -> None:
    try:
        ok, did = True, {"collect": _collect, "report": _report, "write": _write}[p["kind"]](p)
    except Exception as exc:  # noqa: BLE001  # 一个计划出错，不能影响别的
        if p["kind"] == "collect" and store.open_job(p["product_id"], p["platform"]):
            return _wait(p)
        ok, did = False, {"text": str(exc)[:300] if isinstance(exc, ValueError) else f"出错了（{type(exc).__name__}）"}
        kind, what = {"collect": lambda: ("collect_failed", f"{platform_label(p['platform'])}定时采集"), "write": lambda: ("write_failed", "定时写稿"),
                      "report": lambda: ("report_failed", f"定时出{period.KINDS[p['every']]}")}[p["kind"]]()
        send_alert(kind, f"{what}没有做成（{p['schedule_id']}）", "到页面上看原因")
    col("schedules").update_one({"schedule_id": p["schedule_id"]}, {"$set": {"last": {"at": _now(), "ok": ok, **did}}})
    if not ok:
        _wake_priority(p)


def _remind() -> None:
    """每天早上一次：到日子的专题建成任务，再说一声今天到期和过期的任务有几件。"""
    now = _now().astimezone(BEIJING)
    if now.hour < REMIND_HOUR:
        return
    today = now.date().isoformat()
    col("settings").update_one({"_id": "remind"}, {"$setOnInsert": {"day": ""}}, upsert=True)
    if not col("settings").update_one({"_id": "remind", "day": {"$ne": today}}, {"$set": {"day": today}}).modified_count:
        return
    leads.erase_old()  # 放最前面：别的提醒出错，也不能耽误到期抹掉个人信息
    hubs.remind(_now(), today, WHO)
    stale.remind(today, WHO)
    brands = [p["product_id"] for p in col("products").find(live({}), {"product_id": 1})]
    due = [t["due"] for t in col("tasks").find(live({"product_id": {"$in": brands}, "status": {"$in": ["todo", "doing"]}, "due": {"$ne": None, "$lte": today}}), {"due": 1})]
    if due:
        late = sum(d < today for d in due)
        notify.send("task_due", f"{today} 有 {len(due)} 件任务要做完", f"其中 {late} 件已经过期。到「首页 › 任务」看" if late else "到「首页 › 任务」看")


def run_due() -> int:
    """把到点的都做掉，返回做了几个。停机时错过的，开机后只补一次。"""
    n = 0
    _check_full_rounds()
    while p := col("schedules").find_one(live({"on": True, "next_at": {"$lte": _now()}}), sort=[("next_at", 1)]):
        new = next_time(p["every"], p["hour"], p["at_day"], _now())
        mine = col("schedules").find_one_and_update({"schedule_id": p["schedule_id"], "on": True, "next_at": p["next_at"]}, {"$set": {"next_at": new}},
                                                    return_document=ReturnDocument.AFTER)
        if not mine:
            continue  # 别的执行进程先拿到了
        if col("products").find_one(live({"product_id": p["product_id"]})):
            _run({**mine, "next_at": p["next_at"]})
            n += 1
    _remind()
    return n


def tick() -> None:
    """执行进程用。看得太勤没有用，半分钟一次；出错只打印类型，下次再看。"""
    global _looked
    if time.monotonic() - _looked < LOOK_EVERY_S:
        return
    _looked = time.monotonic()
    try:
        run_due()
    except Exception as exc:  # noqa: BLE001
        print(f"[schedule] 出错，稍后再看: {type(exc).__name__}")
