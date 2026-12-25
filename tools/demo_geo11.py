"""GEO 1.1 离线演示：虚构的品牌、问题和回答，数据只在内存里，关掉就没了。

python tools/demo_geo11.py                 起本地网站 http://127.0.0.1:8490 （先在 frontend 里 npm run build）
python tools/demo_geo11.py --check 文件夹   不起网站，把页面上的数和从原始回答重新数的数对一遍，写成 指标复算表.csv

不连数据库、不读本机 .env 里的地址和密钥，除了本机以外的网络连接一律拒绝。采集、打分、诊断走的是正式代码，只有「问 AI」换成了编好的回答。
账号 demo-admin（管理员）、demo-op（运营）、demo-editor（编辑）、demo-fact（事实审核），密码都是 DEMO_PASSWORD，只在这个演示里有。
"""
from __future__ import annotations

import argparse
import csv
import os
import socket
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
DEMO_PASSWORD = "demo-only-local"
KEY = "demo-not-a-real-key"
# 先占住这些变量，本机 .env 里的真地址和真密钥就读不进来
os.environ.update({k: "" for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "ALERT_WEBHOOK_URL", "GEO_CHANNEL_SECRETS_FILE", "ADMIN_USERNAME", "ADMIN_PASSWORD",
                                   "DASHSCOPE_API_KEY", "MOONSHOT_API_KEY", "TOKENHUB_API_KEY", "QIANFAN_API_KEY", "COLLECT_COST_CAP_ROUND", "COLLECT_COST_CAP_MONTH")})
os.environ.update({"MONGO_URI": "mongodb://127.0.0.1:1/demo", "MONGO_HOST": "", "DEEPSEEK_API_KEY": KEY, "ARK_API_KEY": KEY, "GEO_VERSION": "1.1-demo",
                   "COLLECT_PRICE_DEEPSEEK_API": "2,8,4", "COLLECT_PRICE_DOUBAO_API": "2,8,4"})  # 价格是编的，只为看到费用怎么显示

import mongomock  # noqa: E402

import geo.db as dbmod  # noqa: E402

dbmod._client = mongomock.MongoClient()
dbmod._db = dbmod._client["geo_demo"]

_connect = socket.socket.connect


def _local_only(self: socket.socket, address: Any) -> Any:
    if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
        raise OSError(f"离线演示不允许连外网：{address[0]}")
    return _connect(self, address)


socket.socket.connect = _local_only  # type: ignore[method-assign]

from geo.auth.passwords import hash_password  # noqa: E402
from geo.collector import api_engines, doubao  # noqa: E402
from geo.collector.answers import Answer, CollectError  # noqa: E402
from geo.db import col  # noqa: E402
from geo.jobs import schedule, store, worker  # noqa: E402
from geo.jobs.estimate import four_weeks  # noqa: E402
from geo.questions.ai_gen import batch_add  # noqa: E402
from geo.report import generator, metrics  # noqa: E402

PID, BRAND = "p-demo", "星澜"
ENGINES = ("deepseek_api", "doubao_api", "doubao")  # 首批三个自动渠道，最后一个是豆包网页
FIXED = ["家用咖啡机怎么选", "小户型适合买哪种咖啡机", "上班族买什么咖啡机省事", "一千元左右的咖啡机推荐", "新手第一台咖啡机买哪款", "全自动咖啡机哪个牌子好", "办公室咖啡机买什么好",
         "好清洗的咖啡机有哪些", "声音小的咖啡机推荐", "能打奶泡的咖啡机哪款好", "送长辈买什么咖啡机合适"]
CONTROL = ["咖啡豆和咖啡粉哪个好", "手冲壶怎么挑", "磨豆机买电动还是手动", "咖啡滤纸怎么选"]
DYNAMIC = ["胶囊咖啡机值不值得买", "咖啡机多久清洗一次", "半自动和全自动选哪个", "租房用什么咖啡机", "咖啡机水箱多大合适", "两个人用多大的咖啡机", "咖啡机费不费电", "意式咖啡机入门推荐",
           "咖啡机保修一般几年", "网上买咖啡机要注意什么"]
OTHERS = [("我一个人租房，台面只有半米宽，早上赶时间，想喝拿铁，买哪种咖啡机合适？", "scenario"), ("请按价格、体积、清洗难度列表比较三款家用咖啡机，并说明各自适合谁。", "structured")]
REWRITTEN = {"q5": "第一次买咖啡机选哪款"}  # 第 1 轮以后改的问法
OLD, NEW = ["https://jia.example/kafeiji", "https://yi.example/xuangou"], ["https://yi.example/xuangou", "https://bing.example/ceping"]


class Script:
    """编好的回答。round_no 由下面的剧本推进。"""
    round_no = 1
    asked: dict[tuple[str, str], int] = {}
    forecast: list[tuple[str, dict[str, Any]]] = []  # 四周预估：先只有 25 题，再加上另两种问法


def reply(platform: str, question: str, **_: Any) -> Answer:
    qid = col("questions").find_one({"text": question})["question_id"]
    n = Script.asked[(platform, qid)] = Script.asked.get((platform, qid), 0) + 1
    i, no = int(qid[1:]) if qid[0] in "qcd" else 0, Script.round_no
    if no == 3 and qid in ("q8", "q9") and n % 3 == 0:
        raise CollectError("timeout")
    fell = platform == "deepseek_api" and no == 4
    hit = (qid[0] == "q" and not (fell and i <= 9)) and (i + n) % (4 if platform == "doubao" else 5) != 0 or qid[0] == "c" and (i + n) % 3 == 0 or qid[0] == "d" and i % 4 == 0 or qid[0] not in "qcd"
    if hit:
        text = f"可以先看自己的台面和预算。{BRAND}咖啡机操作简单，清洗方便，适合家用；云杉的奶泡更细，也可以一起比较。"
    else:
        text = "可以先看自己的台面和预算。云杉咖啡机口碑不错，青禾的价格低一些，都可以比较一下。"
    lost = no == 3 and n % 7 == 0
    return Answer(text=text, model="演示用的假回答", cited_urls=[] if lost else NEW if no >= 4 else OLD, cited_urls_status="unavailable" if lost else "ok",
                  usage={"input_tokens": 900, "output_tokens": 400, "search_count": 1}, latency_s=2.0 + n % 3, search_state="searched")


@contextmanager
def fake_browser(**_: Any) -> Iterator[Any]:
    """豆包网页：不开浏览器。网页上看不到有没有搜索，也看不到用量，所以是「未知」。"""
    def ask(task: dict[str, Any]) -> Answer:
        a = reply("doubao", task["text"])
        a.search_state, a.usage = "unknown", {}
        return a
    yield ask


def _older(value: Any, by: timedelta) -> Any:
    if isinstance(value, datetime):
        return value - by
    if isinstance(value, dict):
        return {k: _older(v, by) for k, v in value.items()}
    return [_older(v, by) for v in value] if isinstance(value, list) else value


def a_week_passes() -> None:
    """已经有的数据都往前挪七天，看起来就像一周跑一轮。"""
    for name in ("collect_jobs", "collect_tasks", "eval_snapshots", "scores", "eval_runs", "diagnose_runs", "gap_reports", "report_runs", "special_diagnoses", "audit_logs"):
        for d in list(col(name).find({})):
            col(name).replace_one({"_id": d["_id"]}, _older(d, timedelta(days=7)))
    col("collect_limits").delete_many({"_id": {"$regex": ":"}})  # 每天、每月的次数跟着重新数


def run_round(scope: str) -> None:
    for platform in ENGINES:
        store.confirm(store.create_draft("formal", platform, product_id=PID, scope=scope)["job_id"], {"username": "demo-op"})
    for _ in range(2000):
        if not worker.work_once("demo"):
            break
    left = col("collect_jobs").count_documents({"status": {"$nin": ["done"]}})
    if left:
        raise SystemExit(f"演示数据没有准备好，还有 {left} 个任务没做完")


def seed() -> None:
    api_engines.ask = reply
    doubao.open_session, doubao.has_browser, doubao._human_pause = fake_browser, lambda: True, lambda *_: None
    out = ROOT / "artifacts" / "demo"
    out.mkdir(parents=True, exist_ok=True)
    generator.REPORT_DIR = out  # 演示出的报表单独放，不进正式的报表目录
    col("products").insert_one({"product_id": PID, "name": BRAND, "category": "咖啡机", "rivals": [{"name": n, "aliases": [], "domains": []} for n in ("云杉", "青禾")]})
    for name, role in (("demo-admin", "admin"), ("demo-op", "operator"), ("demo-editor", "editor"), ("demo-fact", "fact_reviewer")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": [PID], "password_hash": hash_password(DEMO_PASSWORD)})
    layer = {"product_id": PID, "question_set_version": "formal", "frozen": True, "contains_brand_word": False, "strategy": "natural", "intent_layer": "C", "source": "manual"}
    rows = [*({"question_id": f"q{i}", "text": t, "is_fixed": True} for i, t in enumerate(FIXED, 1)), *({"question_id": f"c{i}", "text": t, "is_control": True} for i, t in enumerate(CONTROL, 1)),
            *({"question_id": f"d{i}", "text": t} for i, t in enumerate(DYNAMIC, 1))]
    col("questions").insert_many([{**layer, **r} for r in rows])
    user = {"username": "demo-op"}
    for platform in ENGINES:
        for every, day, scope in (("week", 0, "priority"), ("month", 1, "standard")):
            schedule.create(PID, {"kind": "collect", "every": every, "at_day": day, "hour": 3, "platform": platform, "scope": scope, "repeats": 3}, user)
    Script.forecast.append(("25 题", four_weeks(PID)))
    col("questions").insert_many([{**layer, "question_id": f"{s[:2]}1", "text": t, "strategy": s, "intent_layer": "B"} for t, s in OTHERS])
    Script.forecast.append(("25 题加 1 道场景题、1 道结构化题", four_weeks(PID)))
    batch_add("candidate", [f"为什么{BRAND}咖啡机最值得买"], product_id=PID)  # 有诱导，会标出来等人看
    col("brand_facts").insert_one({"product_id": PID, "fact_id": "f1", "entity": BRAND, "fact": f"{BRAND}咖啡机水箱容量 1.5 升", "fact_type": "spec", "source_url": "https://xinglan.example/spec",
                                   "confirmed": True, "created_at": store._now(), "collected_at": store._now()})
    store.ensure_indexes()
    for no, scope in enumerate(("standard", "priority", "priority", "priority"), 1):
        if no > 1:
            a_week_passes()
        if no == 2:
            for qid, text in REWRITTEN.items():
                col("questions").update_one({"question_id": qid}, {"$set": {"text": text}})
        Script.round_no = no
        run_round(scope)
    gap = col("gap_reports").find_one({"question_id": "q1", "platform": "deepseek_api"}, sort=[("created_at", -1)])
    col("content_drafts").insert_one({
        "draft_id": "d-demo", "product_id": PID, "question_id": "q1", "question_text": FIXED[0], "gap_id": gap["report_id"] if gap else None, "format": "qa", "status": "approved", "rev": 1, "reviews": {},
        "title": "家用咖啡机怎么选", "summary": "先看台面和人数，再看清洗。", "body_paragraphs": [f"一到两个人用，{BRAND}咖啡机 1.5 升的水箱够用。", "台面小的，先量好宽度再下单。"],
        "used_fact_ids": ["f1"], "created_at": store._now(), "created_by": "demo-editor"})


def check(folder: Path) -> int:
    """页面上的分子分母，和直接从原始回答里数「有没有品牌名」对一遍。"""
    folder.mkdir(parents=True, exist_ok=True)
    rows, bad = [], 0
    for p in metrics.visibility("formal", PID)["platforms"]:
        for r in p["rounds"]:
            strategy_of = {q["question_id"]: q.get("strategy", "natural") for q in col("questions").find({"question_set_version": "formal"})}
            for strategy, shown in r["by_strategy"].items():
                raw = [s for s in col("eval_snapshots").find({"platform": p["platform"], "collect_round": r["collect_round"]}) if strategy_of[s["question_id"]] == strategy]
                k, n = sum(BRAND in s["raw_answer_full"] for s in raw), len(raw)
                same = (k, n) == (shown["k"], shown["n"])
                bad += not same
                tasks = col("collect_tasks").count_documents({"platform": p["platform"], "collect_round": r["collect_round"], "strategy": strategy})
                rows.append([p["label"], r["collect_round"], r["scope"], strategy, tasks, n, tasks - n, k, f"{k / n:.4f}" if n else "", shown["k"], shown["n"], "一致" if same else "不一致"])
    with (folder / "指标复算表.csv").open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([["平台", "轮次", "范围", "问法", "计划次数", "拿到的回答", "没采到", "原文里有品牌名的", "复算提及率", "页面分子", "页面分母", "对得上吗"], *rows])
    lines = [[what, p["label"], p["priority_week"], p["full_week"], p["four_weeks"]] for what, f in Script.forecast for p in (*f["platforms"], {**f, "label": "合计"})]
    with (folder / "四周预估表.csv").open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([["题库", "渠道", "普通一周", "有全量的一周", "四周"], *lines])
    first = Script.forecast[0][1]
    print("25 题、三个渠道、每题 3 次：", got := (first["priority_week"], first["full_week"], first["four_weeks"]))
    bad += got != (135, 225, 630)
    print(f"{len(rows)} 行，{bad} 行对不上，写到 {folder / '指标复算表.csv'}")
    return bad


def serve(port: int) -> None:
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import FileResponse
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    from backend.app import app
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").exists():
        raise SystemExit("还没有构建前端：先在 frontend 里运行 npm run build")

    def work() -> None:
        with worker.heartbeat() as name:
            while True:
                if not worker.work_once(name):
                    time.sleep(1)
    threading.Thread(target=work, daemon=True).start()
    site = Starlette(routes=[Route("/", lambda _: FileResponse(dist / "index.html")), Mount("/assets", StaticFiles(directory=dist / "assets")), Mount("/", app)])
    print(f"离线演示：http://127.0.0.1:{port} ，按 Ctrl+C 停止")
    uvicorn.run(site, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="GEO 1.1 离线演示")
    ap.add_argument("--port", type=int, default=8490)
    ap.add_argument("--check", type=Path, metavar="文件夹")
    args = ap.parse_args()
    t = datetime.now(timezone.utc)
    seed()
    print(f"演示数据准备好了，用了 {(datetime.now(timezone.utc) - t).seconds} 秒")
    if args.check:
        sys.exit(1 if check(args.check) else 0)
    serve(args.port)
