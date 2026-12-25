"""真实 MongoDB 上的采集和发布：两个进程同时跑，或者跑到一半被杀后重启，都不重不漏。

设了 TEST_MONGO_URI 才运行，CI 里有。每次新建一个随机名字的库，结束时只删这个库：
    TEST_MONGO_URI=mongodb://127.0.0.1:27017 python -m pytest tests/test_jobs_mongo.py -q
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from pymongo import MongoClient

import geo.db as dbmod
from geo.db import col
from geo.jobs import store
from geo.publish import tasks

ROOT = Path(__file__).resolve().parents[1]
URI = os.environ.get("TEST_MONGO_URI", "")
needs_mongo = pytest.mark.skipif(not URI, reason="没有设 TEST_MONGO_URI")
PID = "p-mongo"
NOW = datetime.now(timezone.utc)
ALL = [(f"q{q}", i) for q in range(20) for i in range(1, 6)]

# 在另一个进程里跑真的执行进程，只把提问和出报表换成在库里记一笔。租约改短，免得等两分钟
WORKER = """
import os, time
from datetime import timedelta
from geo.collector import api_engines
from geo.collector.answers import Answer
from geo.db import get_db
from geo.jobs import store, worker
from geo.pipeline import run

def ask(platform, text):
    get_db()["asked"].insert_one({"pid": os.getpid()})
    time.sleep(0.03)
    return Answer("星澜可以看看", "m")

api_engines.ask = ask
run.run_pipeline = lambda *a, **k: get_db()["reports"].insert_one({})
store.LEASE, worker.RENEW_EVERY_S, worker.IDLE_S = timedelta(seconds=5), 1, 0.2
get_db()["ready"].insert_one({})
worker.run_forever()
"""

# 发布也一样：真的走一遍领取、占名额、记结果，只把交给平台那一步换成在库里记一笔
PUBLISHER = """
import os, time
SLOW = 0.1
from geo.db import get_db
from geo.publish import keys, sender
from geo.publish.platforms import PLATFORMS
from geo.publish.platforms.base import Sent

def send(content, info, account, mine, task):
    get_db()["sent"].insert_one({"pid": os.getpid(), "title": content["title"]})
    time.sleep(SLOW)
    return Sent("in_review", "1")

PLATFORMS["baijiahao"].send = send
keys.keys_of = lambda account: {"app_id": "fake", "app_token": "fake"}
get_db()["ready"].insert_one({})
while True:
    sender.publish_once(str(os.getpid()))
    time.sleep(0.01)
"""


def _wait(done) -> None:
    deadline = time.time() + 90
    while not done():
        assert time.time() < deadline, "等太久了"
        time.sleep(0.05)


@pytest.fixture()
def db():
    client = MongoClient(URI, serverSelectionTimeoutMS=5000)
    name = f"geo_test_{uuid.uuid4().hex}"
    dbmod._client, dbmod._db = client, client[name]  # 测试完由 conftest 换回假的库
    try:
        col("products").insert_one({"product_id": PID, "name": "星澜"})
        col("questions").insert_many({"question_id": f"q{i}", "text": f"问{i}", "question_set_version": "formal",
                                      "frozen": True, "product_id": PID} for i in range(20))
        yield client[name]
    finally:
        client.drop_database(name)
        client.close()


@pytest.fixture()
def start(db):
    """启动一个执行进程，等它准备好。结束时先停掉进程，再删库。"""
    procs = []

    def go(code: str = WORKER) -> subprocess.Popen:
        procs.append(subprocess.Popen([sys.executable, "-X", "utf8", "-c", code], env={
            **os.environ, "PYTHONPATH": str(ROOT / "src"), "MONGO_URI": URI, "MONGO_DB": db.name,
            "DEEPSEEK_API_KEY": "test-key"}))
        _wait(lambda: db["ready"].count_documents({}) == len(procs))
        return procs[-1]

    yield go
    for p in procs:
        p.kill()
        p.wait()


def _start_job() -> str:
    draft = store.create_draft("formal", "deepseek_api", product_id=PID, repeats=5)
    return store.confirm(draft["job_id"], None)["job_id"]


def _finished(db, job_id: str) -> None:
    """等任务做完，再核对：每次提问正好一条回答，只出一次报表。"""
    _wait(lambda: store.get_job(job_id)["status"] == "done")
    assert Counter((s["question_id"], s["repeat_idx"]) for s in col("eval_snapshots").find()) == Counter(ALL)
    assert store.summary(store.get_job(job_id))["done"] == len(ALL)
    assert db["reports"].count_documents({}) == 1


@needs_mongo
def test_two_processes_never_ask_the_same_question(db, start):
    start(), start()
    job_id = _start_job()
    _finished(db, job_id)
    asked = Counter(a["pid"] for a in db["asked"].find())
    assert len(asked) == 2 and sum(asked.values()) == len(ALL)  # 两个进程都干了活，没有一条问两遍


@needs_mongo
def test_killed_halfway_then_restarted(db, start):
    first = start()
    job_id = _start_job()
    _wait(lambda: db["asked"].count_documents({}) >= 10)
    first.kill()
    first.wait()
    assert 0 < col("eval_snapshots").count_documents({}) < len(ALL)
    start()
    _finished(db, job_id)
    assert db["asked"].count_documents({}) - len(ALL) in (0, 1)  # 只有被杀时正在问的那条会再问一次


@needs_mongo
def test_only_one_job_scores_at_a_time(db):
    """重新打分和采集收尾抢同一个名额。后一个是改状态时撞上唯一索引，内存数据库的做法不一定和它一样。"""
    rescore = lambda: store.queue_scoring("rescore", "formal", "deepseek_api", None, product_id=PID, collect_round=1)["job_id"]  # noqa: E731
    first, collected = rescore(), _start_job()
    with pytest.raises(store.JobError, match="还没做完"):
        rescore()
    col("collect_tasks").update_many({"job_id": collected}, {"$set": {"status": "done"}})
    assert store.claim_finish(first, "w1") and store.claim_finish(collected, "w2") is None
    store.finish(first)
    assert store.claim_finish(collected, "w2")
    with pytest.raises(store.JobError, match="采集后的打分"):
        rescore()


def _queue(titles, accounts, per_day=50):
    """每个标题一篇审过的稿，轮流排到几个账号上。"""
    ok = {"ok": True, "at": NOW}
    for i in range(accounts):
        col("channel_accounts").insert_one({"account_id": f"ca-{i}", "product_id": PID, "platform": "baijiahao", "name": "星澜", "enabled": True,
                                            "auto": False, "per_day": per_day, "gap_minutes": 0, "origin_url": "https://xinglan.example/",
                                            "day": None, "day_used": 0, "last_at": None})
    for i, title in enumerate(titles):
        d = {"draft_id": f"d{i}", "rev": 1, "product_id": PID, "status": "approved", "used_fact_ids": [], "title": title, "summary": "",
             "body_paragraphs": ["星澜咖啡机可以看看。"], "reviews": {"editor": {**ok, "by": "a"}, "fact": {**ok, "by": "b", "fact_marks": {}}},
             "publish_info": {"rev": 1, "is_ad": False, "ai_used": True, "ai_label": "text", "cover_url": ""}}
        col("content_drafts").insert_one(d)
        acc = col("channel_accounts").find_one({"account_id": f"ca-{i % accounts}"})
        tasks.create(d, 1, acc, {"username": "ed"})


@needs_mongo
def test_two_processes_never_publish_the_same_draft(db, start):
    titles = [f"星澜咖啡机值不值得买{i}" for i in range(30)]
    _queue(titles, accounts=30)
    start(PUBLISHER), start(PUBLISHER)
    _wait(lambda: col("publish_tasks").count_documents({"status": "in_review"}) == 30)
    sent = list(db["sent"].find())
    assert sorted(s["title"] for s in sent) == sorted(titles) and len({s["pid"] for s in sent}) == 2


@needs_mongo
def test_two_processes_keep_the_daily_limit(db, start):
    _queue([f"星澜咖啡机值不值得买{i}" for i in range(12)], accounts=1, per_day=3)
    start(PUBLISHER), start(PUBLISHER)
    _wait(lambda: col("publish_tasks").count_documents({"status": "in_review"}) == 3)
    time.sleep(1)  # 多等一会儿，看会不会超
    assert db["sent"].count_documents({}) == 3 and col("channel_accounts").find_one()["day_used"] == 3
    assert col("publish_tasks").count_documents({"status": "waiting"}) == 9


@needs_mongo
def test_killed_while_publishing_is_never_sent_again(db, start):
    _queue(["星澜咖啡机值不值得买"], accounts=1)
    first = start(PUBLISHER.replace("SLOW = 0.1", "SLOW = 60"))
    _wait(lambda: db["sent"].count_documents({}) == 1)
    first.kill()
    first.wait()
    assert col("publish_tasks").find_one()["status"] == "sending"
    col("publish_tasks").update_one({}, {"$set": {"lease_until": NOW - timedelta(minutes=1)}})
    start(PUBLISHER)
    _wait(lambda: col("publish_tasks").find_one()["status"] == "unknown")
    time.sleep(1)
    assert db["sent"].count_documents({}) == 1


def test_ci_uses_the_deployed_mongo_version():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["backend"]
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert ci["services"]["mongo"]["image"] == compose["services"]["mongo"]["image"]
    assert ci["env"]["TEST_MONGO_URI"]
