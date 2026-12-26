"""每个写接口都要留操作日志。加了新的写接口，要在这里补一条调用；确实不用记的写进 NO_LOG 并说明原因。数据全部虚构。"""
from __future__ import annotations

import io
from datetime import datetime, timezone

import docx
import openpyxl
import pytest
from PIL import Image
from bson import ObjectId
from fastapi.testclient import TestClient

from backend.app import app
from geo.collector import manual
from geo.content import evidence
from geo.db import col
from geo.diagnosis.fetch import Page
from geo.facts.store import add_fact
from geo.facts.versions import fact_marks
from geo.ingest.store import import_document
from geo.jobs import store
from geo.report import generator
from geo.scoring.r4 import RULE_VERSION
from geo.utils.product_match import BASELINE_PRODUCT_ID

PID = "p-xl"
AT = datetime(2026, 12, 20, tzinfo=timezone.utc)
SNAP = ObjectId("65f000000000000000000001")

NO_LOG = {
    "POST /api/runs/api-engines/preview": "仅读取请求模板，不保存问句，不调用上游",
    "POST /api/auth/login": "只建登录会话；密码连续输错另有 login_rate_limited",
    "POST /api/auth/logout": "只删自己的登录会话",
    "POST /api/runs/estimate": "只算预估，草稿一小时后作废；确认开始时记 collect_start",
    "PUT /api/imports/draft": "只存自己的草稿；确认导入时记 answers_imported",
    "POST /api/imports/file": "只存自己的草稿；确认导入时记 answers_imported",
    "POST /api/facts/ask": "只问答，不写数据",
    "POST /api/assistant": "只查，不写数据",
    "POST /api/facts/ask/stream": "只问答，不写数据",
    "POST /api/content/check": "只检查别人写的稿，不写数据",
    "POST /api/machine/poll": "采集机领问题，不是人的操作；任务开始和暂停另有 collect_start、collect_pause",
    "POST /api/machine/alive": "采集机报告自己还在",
    "POST /api/machine/result": "采集机交回答，存在 eval_snapshots",
    "POST /api/machine/stuck": "采集机说浏览器打不开；任务暂停时另记 collect_pause",
    "POST /api/settings/notify/test": "只发一条测试消息，不写数据",
    "POST /api/publish/accounts/{account_id}/check": "只试一下连得通不通，不写数据，不停账号",
    "POST /api/helper/tasks/{task_id}/published": "用助手的钥匙，不是登录的人；填好以后记 publish_result，由 test_helper.py 查",
    "POST /api/settings/llm/probe": "只测模型通不通，不写数据",
    "POST /api/form": "读者留言，不是登录的人；内容是个人信息，不进日志，由 test_leads.py 查",
}

DRAFT = {"rev": 1, "title": "星澜咖啡机怎么选", "summary": "看容量和清洗", "body_paragraphs": ["先看容量，再看好不好清洗。"]}
ANSWER = {"type": "spec", "question": "水箱多大", "text": "水箱容量 1.5 升。", "used_fact_ids": [""], "valid_from": "2026-12-01", "valid_to": "2099-12-31"}
INFO = {"rev": 1, "is_ad": False, "ai_used": True, "ai_label": "text", "cover_url": ""}
FACT = {"fact": "星澜咖啡机水箱容量 1.5 升", "fact_type": "spec", "source_url": "https://example.com/spec"}

LOG = b'1.2.3.4 - - [20/Dec/2026:10:00:00 +0800] "GET /a HTTP/1.1" 200 1 "-" "Mozilla/5.0 (compatible; Baiduspider/2.0)"\n'


def photo() -> bytes:
    Image.new("RGB", (4, 4)).save(out := io.BytesIO(), "JPEG")
    return out.getvalue()


def form() -> bytes:
    """一份没有填的缺证据表格。"""
    wb, out = openpyxl.Workbook(), io.BytesIO()
    wb.active.append(evidence.HEAD)
    wb.save(out)
    return out.getvalue()


# 路径里的编号都对应 library() 里放好的数据
IDS = {"link_id": "lk1", "form_id": "lf-1", "lead_id": "ld1", "helper_id": "hp1", "question_id": "q1", "job_id": "", "action": "cancel", "run_id": "r1", "fact_id": "", "doc_id": "d1",
       "report_id": "g1", "draft_id": "dr1", "pending_id": "pf1", "record_id": "pub1", "comparison_id": "c1",
       "user_id": "u1", "product_id": PID, "item_id": "i1", "review_id": "v1", "snapshot_id": str(SNAP), "account_id": "ca1", "task_id": "pt1", "site_id": "zhihu", "import_id": "",
       "comment_id": "cm1", "work_id": "t1", "answer_id": "ra1", "share_id": "sh1", "schedule_id": "sc1", "machine_id": "mc1", "post_id": "cp1",
       "key": "appliance", "key_id": "ok1", "special_id": "sd1", "picture_id": "pic1"}

HUB = {"title": "咖啡机怎么选", "summary": "", "body_paragraphs": ["先看水箱大小，再看好不好洗。"], "record_ids": ["w1", "w2"], "every": 30}

# 接口 -> 请求内容。product_id 每次都带
CALLS: dict[str, dict] = {
    "POST /api/questions/seed": {},
    "POST /api/questions/generate": {"json": {"product_id": PID}},
    "POST /api/questions/batch": {"json": {"product_id": PID, "items": ["咖啡机多久清洗一次比较好"]}},
    "POST /api/questions/confirm": {"json": {"product_id": PID, "ids": ["q2"]}},
    "PUT /api/questions/{question_id}/layer": {"json": {"product_id": PID, "layer": "B"}},
    "PUT /api/runs/monthly-cap": {"params": {"platform": "doubao", "limit": 100}},
    "PUT /api/questions/fixed": {"json": {"product_id": PID, "ids": ["q1"], "is_fixed": True}},
    "POST /api/questions/group": {"json": {"product_id": PID, "ids": ["q1"], "group": "清洗"}},
    "POST /api/questions/templates/{key}": {"json": {"product_id": PID, "questions": ["性价比高的咖啡机有哪些值得买"]}},
    "POST /api/questions/batch_delete": {"json": {"product_id": PID, "ids": ["q1"]}},
    "DELETE /api/questions/{question_id}": {},
    "POST /api/runs": {"params": {"job_id": "", "confirm": True}},
    "POST /api/runs/jobs/{job_id}/{action}": {},
    "POST /api/imports/{import_id}/confirm": {"params": {"rev": 1}},
    "POST /api/reports": {},
    "POST /api/reports/client": {},
    "POST /api/reports/{run_id}/review": {"json": {"status": "approved"}},
    "POST /api/reports/period": {"json": {"product_id": PID, "kind": "week", "day": "2026-12-20"}},
    "POST /api/reports/{run_id}/shares": {"ids": {"run_id": "r2"}, "json": {"days": 7}},
    "DELETE /api/reports/shares/{share_id}": {},
    "POST /api/schedules": {"json": {"product_id": PID, "kind": "report", "every": "week", "hour": 8}},
    "PUT /api/schedules/{schedule_id}": {"json": {"on": False}},
    "DELETE /api/schedules/{schedule_id}": {},
    "POST /api/machines": {"json": {"name": "前台那台"}},
    "POST /api/machines/{machine_id}/stop": {},
    "POST /api/open-keys": {"json": {"product_id": PID, "name": "客户的报表"}},
    "POST /api/open-keys/{key_id}/stop": {},
    "POST /api/site/check": {"json": {"product_id": PID, "domain": "xinglan.example"}},
    "POST /api/site/visits": {"files": {"file": ("access.log", LOG)}},
    "PUT /api/settings/notify": {"json": {"on": {"round_done": False}}},
    "DELETE /api/reports/{run_id}": {},
    "POST /api/facts": {"json": {**FACT, "fact": "星澜咖啡机保修 2 年"}},
    "POST /api/inspection/{snapshot_id}": {"json": {"agree": True}},
    "PUT /api/facts/{fact_id}": {"json": {"fact": "星澜咖啡机水箱容量 1.8 升"}},
    "PUT /api/facts/{fact_id}/triples": {"json": {"triples": None}},
    "POST /api/facts/{fact_id}/review": {},
    "POST /api/facts/versions": {},
    "POST /api/facts/import": {"files": {"file": ("说明.docx", b"")}},
    "POST /api/facts/import/url": {"json": {"product_id": PID, "urls": ["https://xinglan.example/a"]}},
    "POST /api/leads/forms": {"json": {"product_id": PID, "title": "留言", "owner": "星澜", "contact": "a@b.example", "public_url": "https://geo.example.com"}},
    "PUT /api/leads/forms/{form_id}": {"json": {"title": "问问我们"}},
    "DELETE /api/leads/forms/{form_id}": {},
    "PUT /api/leads/{lead_id}": {"json": {"status": "doing"}},
    "DELETE /api/leads/{lead_id}": {},
    "POST /api/pictures": {"files": {"file": ("a.jpg", photo())}, "data": {"note": "咖啡机的水箱"}},
    "PATCH /api/pictures/{picture_id}": {"json": {"note": "新的说明"}},
    "DELETE /api/pictures/{picture_id}": {},
    "PUT /api/content/drafts/{draft_id}/pictures": {"json": {"rev": 1, "pictures": [{"picture_id": "pic1", "after": 1}]}},
    "POST /api/facts/conflict": {"params": {"fact_id": ""}},
    "POST /api/facts/resolve": {"params": {"fact_id": "", "keep_id": ""}},
    "POST /api/facts/{fact_id}/confirm": {},
    "POST /api/facts/confirm_all": {},
    "DELETE /api/facts/documents/{doc_id}": {},
    "DELETE /api/facts/{fact_id}": {},
    "POST /api/collect/assist": {"json": {"text": "246810", "keys": ["Enter"]}},
    "POST /api/diagnose": {},
    "POST /api/special-diagnoses/{special_id}/decision": {"json": {"ok": False, "note": "已知原因"}},
    "POST /api/gaps/{report_id}/cause": {"json": {}},
    "POST /api/gaps/{report_id}/cause/review": {"json": {"seen": "buried", "ok": True}},
    "POST /api/content/generate": {"params": {"gap_id": "g1"}},
    "POST /api/content/generate/batch": {"json": {"product_id": PID, "question_ids": ["q1"], "format": "compare"}},
    "POST /api/hubs": {"json": {**HUB, "product_id": PID}},
    "PUT /api/hubs/{draft_id}": {"ids": {"draft_id": "hub1"}, "json": {**HUB, "rev": 1}},
    "POST /api/publish/records/{record_id}/seen": {},
    "POST /api/recipes": {"json": {"product_id": PID, "format": "qa", "plan": "先想清楚", "write": "写短一点"}},
    "PUT /api/recipes/use": {"json": {"product_id": PID, "format": "qa", "recipe_id": "wr1"}},
    "POST /api/recipes/{recipe_id}/try": {"ids": {"recipe_id": "wr1"}, "json": {"question_id": "q1"}},
    "POST /api/hubs/{draft_id}/seen": {"ids": {"draft_id": "hub1"}},
    "POST /api/content/patch": {"params": {"gap_id": "g1"}},
    "POST /api/content/evidence/import": {"params": {"confirm": True}, "files": {"file": ("资料.xlsx", form())}},
    "POST /api/content/evidence/rewrite": {"json": {"keys": ["e-1"]}},
    "PUT /api/content/drafts/{draft_id}": {"json": {**DRAFT, "title": "星澜咖啡机怎么挑"}},
    "POST /api/content/drafts/{draft_id}/review": {"json": {"kind": "editor", "ok": True, "rev": 1}},
    "POST /api/content/checklist": {"json": {"keys": ["warranty"]}},
    "DELETE /api/content/{draft_id}": {},
    "DELETE /api/content/pending/{pending_id}": {},
    "POST /api/publish": {"json": {"draft_id": "dr1", "channel": "官网", "published_url": "https://example.com/a", "owner": "甲"}},
    "DELETE /api/publish/{record_id}": {},
    "POST /api/publish/accounts": {"json": {"product_id": PID, "platform": "zhihu", "name": "星澜", "per_day": 1, "gap_minutes": 60}},
    "PUT /api/publish/accounts/{account_id}": {"json": {"per_day": 2}},
    "POST /api/publish/accounts/{account_id}/state": {"json": {"enabled": False, "reason": "客户叫停"}},
    "PUT /api/publish/drafts/{draft_id}/info": {"json": INFO},
    "POST /api/publish/links": {"json": {"product_id": PID, "url": "https://example.com/new", "title": "新的"}},
    "POST /api/helpers": {"json": {"name": "办公室的电脑"}},
    "POST /api/helpers/{helper_id}/stop": {},
    "POST /api/publish/links/import": {"json": {"product_id": PID}},
    "PUT /api/publish/links/{link_id}": {"json": {"title": "改名"}},
    "POST /api/publish/links/{link_id}/check": {},
    "DELETE /api/publish/links/{link_id}": {},
    "POST /api/publish/tasks": {"json": {"draft_id": "dr1", "rev": 1, "account_id": "ca1"}},
    "PUT /api/publish/tasks/{task_id}/schedule": {"json": {"not_before": "2099-01-03"}},
    "PUT /api/products/{product_id}/voice": {"json": {"style": "像朋友说话", "avoid": ["神器"]}},
    "POST /api/tasks": {"json": {"product_id": PID, "title": "补价格表", "kind": "fact"}},
    "PUT /api/tasks/{work_id}": {"json": {"status": "done"}},
    "POST /api/publish/tasks/{task_id}/result": {"json": {"result": "cancelled"}},
    "POST /api/publish/tasks/{task_id}/withdraw": {"ids": {"task_id": "pt2"}, "json": {"reason": "过期了", "by_hand": True}},
    "POST /api/replies/paste": {"json": {"account_id": "ca1", "title": "怎么挑", "texts": ["多高？"]}},
    "PUT /api/replies/items/{comment_id}/text": {"json": {"no": 1, "text": "容量是 1.5 升。"}},
    "POST /api/replies/items/{comment_id}/send": {"json": {"no": 1}},
    "POST /api/replies/items/{comment_id}/result": {"json": {"result": "ignored"}},
    "POST /api/replies/answers": {"json": {**ANSWER, "product_id": PID}},
    "PUT /api/replies/answers/{answer_id}": {"json": {**ANSWER, "rev": 1, "question": "水箱容量多大"}},
    "POST /api/replies/answers/{answer_id}/review": {"json": {"kind": "editor", "ok": True, "rev": 1}},
    "POST /api/replies/answers/{answer_id}/stop": {"json": {"reason": "先停一下"}},
    "PUT /api/replies/accounts/{account_id}": {"json": {"limits": {"per_day": 5}}},
    "POST /api/replies/accounts/{account_id}/auto": {"json": {"on": False, "reason": "先关掉"}},
    "POST /api/replies/accounts/{account_id}/duty": {},
    "POST /api/replies/posts/{post_id}/resume": {},
    "POST /api/retest": {},
    "PUT /api/retest/published/{record_id}/questions": {"json": {"question_ids": ["q1"]}},
    "PUT /api/retest/controls": {"json": {"product_id": PID, "question_ids": ["q1"]}},
    "POST /api/comparisons/{comparison_id}/review": {"json": {"status": "approved"}},
    "DELETE /api/retest/{comparison_id}": {},
    "POST /api/deploy": {"params": {"draft_id": "dr1"}},
    "PUT /api/settings/llm": {"json": {"model": "m-1"}},
    "PUT /api/settings/company": {"json": {"name": "晴川科技"}},
    "POST /api/settings/users": {"json": {"username": "new", "password": "pw"}},
    "PUT /api/settings/users/{user_id}": {"json": {"products": [PID]}},
    "DELETE /api/settings/users/{user_id}": {},
    "POST /api/products": {"json": {"name": "云杉"}},
    "PUT /api/products/{product_id}": {"json": {"category": "咖啡机"}},
    "DELETE /api/products/{product_id}": {},
    "POST /api/trash/restore": {"json": {"kind": "question", "id": "q3", "product_id": PID}},
    "POST /api/goldset/labels": {"json": {"item_id": "i1", "answer": {"mentioned": False}}},
    "POST /api/goldset/items/{item_id}/open": {"params": {"confirm": True}},
    "POST /api/verify/{review_id}": {"json": {"result": "not_wrong"}},
    "PUT /api/rivals": {"json": {"product_id": PID, "domains": ["xinglan.example"], "rivals": [{"name": "云杉"}]}},
    "POST /api/where/sites": {"json": {"name": "甲社区", "domains": ["a.example"]}},
    "PUT /api/where/sites/{site_id}": {"json": {"name": "知乎", "domains": ["zhihu.com"], "publish": "limited", "rev": 0}},
}


def write_routes() -> set[str]:
    return {f"{m.upper()} {path}" for path, ops in app.openapi()["paths"].items()
            for m in ops if m.upper() in ("POST", "PUT", "PATCH", "DELETE")}


def test_every_write_route_is_listed():
    assert write_routes() == set(CALLS) | set(NO_LOG)
    assert not set(CALLS) & set(NO_LOG)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """要用模型的步骤换成假的：这里只看有没有留日志。"""
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)
    monkeypatch.setattr("geo.questions.ai_gen.complete_json", lambda *a, **k: {"questions": [{"text": "一个人住买什么咖啡机好用"}]})
    monkeypatch.setattr("backend.routers.facts.import_document", lambda *a, **k: {"candidate_facts": 1, "chunks": 1, "reused": False})
    monkeypatch.setattr("geo.ingest.store.fetch_page", lambda url: Page(url, 200, "<p>水箱容量 1.5 升。</p>".encode(), "utf-8"))
    monkeypatch.setattr("backend.routers.diagnose.run_diagnosis", lambda *a, **k: {"diagnose_run_id": "dg2"})
    monkeypatch.setattr("backend.routers.diagnose.check_gap", lambda *a: {"stage": "unknown", "reason": "no_own_page", "evidence": []})
    monkeypatch.setattr("backend.routers.content.queue_draft", lambda *a, **k: {"status": "queued", "draft_id": "dr2"})
    monkeypatch.setattr("geo.work.batch.queue_draft", lambda *a, **k: {"status": "queued", "draft_id": "dr2", "message": ""})
    monkeypatch.setattr("backend.routers.content.evidence.rewrite", lambda *a: {"queued": 1, "draft_ids": ["dr2"], "skipped": []})
    monkeypatch.setattr("backend.routers.content.patch_for_gap", lambda *a, **k: {"status": "approved", "draft_id": "dr2"})
    monkeypatch.setattr("geo.deploy.check.fetch.fetch_page", lambda url, **k: Page(url, error="没能连上这个网址"))
    monkeypatch.setattr("geo.replies.sender.send", lambda *a, **k: "replied")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    with TestClient(app) as c:
        token = c.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


@pytest.fixture
def library():
    """每类数据各放一条。返回路径和参数里要用的编号。"""
    mine = {"product_id": PID, "created_at": AT}
    col("products").insert_many([{"product_id": PID, "name": "星澜", "category": "咖啡机", "domains": ["xinglan.example"]}, {"product_id": BASELINE_PRODUCT_ID, "name": "晴川"}])
    formal = {**mine, "question_set_version": "formal", "frozen": True, "intent_layer": "A"}
    col("questions").insert_many([
        {**formal, "question_id": "q1", "text": "咖啡机怎么挑"},
        {**mine, "question_id": "q2", "text": "咖啡机哪个牌子好", "question_set_version": "candidate", "status": "draft"},
        {**formal, "question_id": "q3", "text": "咖啡机多少钱", "deleted_at": AT}])
    fact, other = (add_fact("星澜", t, "spec", FACT["source_url"], product_id=PID) for t in (FACT["fact"], "星澜咖啡机重 6 千克"))
    col("brand_facts").update_one({"fact_id": fact["fact_id"]}, {"$set": {"triples_edited": {"by": "乙", "at": AT}}})
    fact = col("brand_facts").find_one({"fact_id": fact["fact_id"]})
    answer = "星澜咖啡机水箱容量 2 升。"
    col("eval_snapshots").insert_one({
        "_id": SNAP, "question_id": "q1", "question_set_version": "formal", "product_id": PID, "platform": "doubao",
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": False, "collect_round": 1, "repeat_idx": 1,
        "raw_answer_full": answer, "collected_at": AT, "cited_urls": []})
    col("review_queue").insert_one({
        **mine, "_id": "v1", "snapshot_id": SNAP, "fact_id": fact["fact_id"], "fact_mark": fact_marks([fact])[fact["fact_id"]],
        "span": "容量 2 升", "start": answer.index("容量 2 升"), "open": True, "decision": None, "error_type": "数值错误",
        "collect_round": 1, "platform": "doubao"})
    col("gap_reports").insert_one({**mine, "report_id": "g1", "question_id": "q1", "gap_type": "visibility", "severity": "high",
                                   "cause": {"stage": "usable", "reason": "buried", "evidence": []}})
    col("special_diagnoses").insert_one({**mine, "_id": "s", "special_id": "sd1", "status": "pending", "platform": "doubao", "base_round": 1, "cur_round": 2})
    done = {"ok": True, "at": AT}
    col("content_drafts").insert_one({
        **mine, **DRAFT, "draft_id": "dr1", "status": "approved", "used_fact_ids": [], "publish_info": INFO,
        "reviews": {"editor": {**done, "by": "乙"}, "fact": {**done, "by": "丙", "fact_marks": {}}}})
    col("report_runs").insert_one({**mine, "run_id": "r1", "audience": "client", "review": {"status": "draft"}})
    col("report_runs").insert_one({**mine, "run_id": "r2", "audience": "client", "review": {"status": "approved"}})
    col("schedules").insert_one({**mine, "schedule_id": "sc1", "kind": "report", "every": "day", "at_day": 0, "hour": 8, "on": True, "next_at": AT})
    col("open_keys").insert_one({**mine, "key_id": "ok1", "name": "旧的", "stopped_at": None})
    col("machines").insert_one({"machine_id": "mc1", "name": "旧的", "stopped_at": None})
    col("report_shares").insert_one({**mine, "share_id": "sh1", "run_id": "r2", "revoked_at": None})
    col("retest_comparisons").insert_one({**mine, "comparison_id": "c1", "review": {"status": "draft"}})
    col("documents").insert_one({**mine, "doc_id": "d1", "filename": "说明.docx"})
    col("pending_facts").insert_one({**mine, "pending_id": "pf1", "status": "pending"})
    col("scores").insert_one({**mine, "snapshot_id": SNAP, "rule_version": RULE_VERSION, "dimensions": {}, "total_score": None})
    col("publish_records").insert_one({**mine, "record_id": "pub1", "draft_id": "dr0"})
    col("publish_records").insert_many([{**mine, "record_id": i, "draft_id": i, "platform": "wordpress", "published_url": f"https://xinglan.example/{i}",
                                         "published_at": AT, "content": {"title": f"文章 {i}", "summary": ""}} for i in ("w1", "w2")])
    col("content_drafts").insert_one({**mine, "draft_id": "hub1", "kind": "hub", "status": "approved", "title": "旧的", "summary": "", "body_paragraphs": ["旧的"],
                                      "items": [], "used_fact_ids": [], "rev": 1, "every": 30, "checked_at": AT, "reviews": {"editor": None, "fact": None}})
    col("channel_accounts").insert_one({**mine, "account_id": "ca1", "platform": "zhihu", "name": "星澜", "enabled": True, "auto": False,
                                          "replies": {"limits": {"end_hour": 24}}})
    col("publish_tasks").insert_one({**mine, "task_id": "pt1", "draft_id": "dr0", "rev": 1, "account_id": "ca1", "platform": "zhihu",
                                     "status": "waiting", "attempt": 0})
    col("publish_tasks").insert_one({**mine, "task_id": "pt2", "draft_id": "dr9", "rev": 1, "account_id": "ca1", "platform": "zhihu",
                                     "status": "published", "attempt": 1, "published_url": "https://zhuanlan.zhihu.com/p/9"})
    marks = fact_marks([fact])
    answer_doc = {**mine, **ANSWER, "used_fact_ids": list(marks), "answer_id": "ra1", "about": "", "rev": 1, "status": "approved", "reviews": {}}
    col("reply_answers").insert_one(answer_doc)
    col("comment_posts").insert_one({**mine, "post_id": "cp1", "account_id": "ca1", "key": "k", "title": "怎么挑", "stopped": {"reason": "有投诉", "at": AT}})
    col("comments").insert_one({
        **mine, "comment_id": "cm1", "account_id": "ca1", "post_id": "cp1", "key": "k", "platform": "zhihu", "source": "paste", "text": "水箱多大？", "status": "ready",
        "type": "usage", "level": "click", "reply": {"no": 1, "text": "水箱 1.5 升。", "by_ai": True, "answer_id": None, "answer_rev": None,
                                                     "used_fact_ids": list(marks), "fact_marks": marks}})
    col("writing_recipes").insert_one({**mine, "recipe_id": "wr1", "format": "qa", "no": 1, "plan": "甲", "write": "乙", "in_use": False, "trial": None})
    col("helpers").insert_one({"helper_id": "hp1", "name": "旧的", "user_id": "u1", "stopped_at": None})
    col("link_pool").insert_one({**mine, "_id": "lk1", "link_id": "lk1", "url": "https://example.com/a", "title": "旧的", "keywords": [], "enabled": True})
    col("lead_forms").insert_one({**mine, "form_id": "lf-1", "title": "旧的"})
    col("leads").insert_one({**mine, "lead_id": "ld1", "status": "new"})
    col("pictures").insert_one({**mine, "picture_id": "pic1", "note": "旧的", "kind": "image/jpeg", "data": b"x"})
    col("tasks").insert_one({**mine, "task_id": "t1", "title": "写一篇", "kind": "write", "status": "todo", "assignee": None, "due": None})
    col("users").insert_one({"user_id": "u1", "username": "yunying", "role": "operator", "password_hash": "x", "products": []})
    col("gold_items").insert_one({
        **mine, "item_id": "i1", "split": "practice", "group": "g", "question": "咖啡机怎么挑", "answer": answer,
        "brand": "星澜", "facts_version": None})
    job = store.create_draft("formal", "deepseek_api", product_id=PID, repeats=1)["job_id"]
    typed = manual.save("formal", "doubao", 1, [{"question_id": "q1", "repeat": 1, "text": answer, "urls": "", "no_urls": "none",
                                                 "asked_at": "2026-12-20 10:00", "asked_by": "甲"}], [], product_id=PID, user={"username": "admin"})
    return {"job_id": job, "import_id": typed["job_id"], "fact_id": fact["fact_id"], "keep_id": other["fact_id"]}


def test_repeating_a_write_that_changes_nothing_is_not_logged_as_new(client, library, tmp_path, monkeypatch):
    """事实以前录过、资料以前导入过：返回原来那条，日志里不能写成又是谁新加的。"""
    monkeypatch.setattr("backend.routers.facts.import_document", import_document)
    d = docx.Document()
    d.add_paragraph("星澜咖啡机保修 2 年")
    d.save(tmp_path / "保修.docx")
    file = {"files": {"file": ("保修.docx", (tmp_path / "保修.docx").read_bytes())}}
    for path, call, action in (("/api/facts", {"json": FACT}, "fact_added"),
                               ("/api/facts/import", file, "document_imported")):
        params = {"product_id": PID, **call.pop("params", {})}
        for _ in range(2):
            r = client.post(path, params=params, **call)
            assert r.status_code == 200, r.text
        assert r.json()["reused"] is True
        assert col("audit_logs").count_documents({"action": action}) == (0 if action == "fact_added" else 1)


@pytest.mark.parametrize("route", CALLS)
def test_write_leaves_a_log(route, client, library):
    method, path = route.split(" ")
    call = dict(CALLS[route])
    if "action" in path:
        store.confirm(library["job_id"], None)
    col("audit_logs").delete_many({})  # 准备数据时留下的不算
    if "used_fact_ids" in (body := call.get("json") or {}):
        call["json"] = {**body, "used_fact_ids": [library["fact_id"]]}
    params = {"product_id": PID, **{k: library.get(k) or v for k, v in call.pop("params", {}).items()}}
    ids = {**IDS, **call.pop("ids", {})}
    r = client.request(method, path.format(**{k: v or library[k] for k, v in ids.items()}), params=params, **call)
    assert r.status_code == 200, r.text
    logs = list(col("audit_logs").find({"actor.username": "admin"}))
    assert logs, "没有留操作日志"
    assert "246810" not in str(logs)  # 远程输入的可能是验证码，日志里不能有
