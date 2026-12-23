"""写稿分步做：定提纲、写、检查、挑毛病、按意见改；放在后台，断了能接着来。模型是假的，数据全部虚构。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.content import generator
from geo.content.formats import FORMATS
from geo.db import col
from geo.facts.store import add_fact
from geo.jobs import store
from geo.jobs.store import JobError
from geo.llm.client import LLMError

PID, B = "p-hl", "呼噜蓝"
P = {"product_id": PID}
Q = "家里养猫用什么扫地机器人比较好"
FACTS = ["呼噜蓝 S3 扫地机器人的吸力为 6000Pa", "呼噜蓝 S3 扫地机器人的售价为 2299 元", "呼噜蓝 S3 扫地机器人支持自动集尘",
         "呼噜蓝 S3 适合养宠物的家庭，滚刷为防缠绕胶刷，毛发不容易缠住。"]
BODY = [
    "家里养猫，先看滚刷会不会缠毛，再看吸力和倒灰方不方便。按这个标准，呼噜蓝 S3 可以选：它的滚刷是防缠绕胶刷，本来就是按养宠物的家庭做的。",
    "猫毛又细又长，普通毛刷扫几天就会绕成一圈，要翻过来拿剪刀剪。S3 换成了胶刷，毛发不容易缠住，日常少一道活。",
    "猫砂和浮毛要靠吸力带走，S3 的吸力是 6000Pa。扫完能自动集尘，不用每次弯腰倒尘盒，鼻子敏感的人也少吸一口灰。",
    "价格是 2299 元。家里不养宠物、地面也好打扫的话，不一定要选防缠绕的款式，把预算放在别的地方更合适。"]
PLAN = {"reader": "养猫，怕缠毛", "best": [4], "can_answer": True, "answer": "可以选 S3，滚刷不容易缠毛", "choose": ["滚刷：猫毛会缠"],
        "points": [{"say": "滚刷不缠毛", "facts": [4]}, {"say": "吸得走猫砂", "facts": [1, 3]}, {"say": "价格", "facts": [2]}], "missing": []}
TEXT = {"title": "家里养猫怎么选扫地机器人", "summary": "看滚刷会不会缠毛", "body": BODY}
OK = {"problems": []}


class Model:
    """按步骤给出准备好的回答；一步准备了几个就依次用，用完了重复最后一个。"""

    def __init__(self, **answers):
        self.answers = {"plan": [PLAN], "write": [TEXT], "critic": [OK], "revise": [TEXT], **{k: v if isinstance(v, list) else [v] for k, v in answers.items()}}
        self.asked: list[tuple[str, str]] = []

    def __call__(self, system, user):
        step = "critic" if "审稿人" in system else "plan" if "只定提纲" in user else "revise" if "审稿提的问题" in user else "write"
        self.asked.append((step, user))
        left = self.answers[step]
        out = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(out, Exception):
            raise out
        return out

    @property
    def steps(self):
        return [s for s, _ in self.asked]


@pytest.fixture
def seed(monkeypatch):
    store.ensure_indexes()
    col("products").insert_one({"name": B, "category": "扫地机器人", **P})
    col("questions").insert_one({"question_id": "q1", "text": Q, "question_set_version": "formal", **P})
    col("gap_reports").insert_one({"report_id": "g1", "question_id": "q1", "question_set_version": "formal", "created_at": datetime(2026, 12, 20), **P})
    for t in FACTS:
        add_fact(B, t, "spec", "https://e.example/s3", **P)

    def use(**answers):
        m = Model(**answers)
        monkeypatch.setattr(generator, "complete_json", m)
        return m
    return use


def draft():
    [d] = col("content_drafts").find()
    return d


def write(fmt="qa", site="", **kw):
    return generator.generate_for_gap("g1", fmt, site, **P, **kw)


# ---- 一篇写成 ----
def test_a_draft_is_written_step_by_step_and_every_step_is_kept(seed):
    m = seed()
    assert write()["status"] == "approved"
    d = draft()
    assert m.steps == ["plan", "write", "critic"] and [s["step"] for s in d["steps"]] == ["plan", "write", "check"]
    assert (d["format"], d["prompt_version"], d["entity"], d["question_text"]) == ("qa", FORMATS["qa"].version, B, Q)
    assert d["body_paragraphs"][:-1] == BODY and f"我们是{B}品牌方" in d["body_paragraphs"][-1]
    assert d["rev"] == 1 and d["reviews"] == {} and d["publishable"] is False
    assert not {"open_key", "lease_owner"} & d.keys()
    assert len(d["used_fact_ids"]) == 4 and d["source_urls"] == ["https://e.example/s3"]


def test_the_critic_does_not_see_the_outline(seed):
    m = seed()
    write()
    [seen] = [u for s, u in m.asked if s == "critic"]
    assert Q in seen and BODY[0] in seen and all(f in seen for f in FACTS)
    assert PLAN["reader"] not in seen and PLAN["points"][0]["say"] not in seen


@pytest.mark.parametrize("fmt", FORMATS)
def test_each_format_has_its_own_instructions(seed, fmt):
    m = seed()
    write(fmt)
    user = next(u for s, u in m.asked if s == "write")
    assert FORMATS[fmt].write.split("\n")[0] in user and draft()["prompt_version"] == FORMATS[fmt].version
    assert len({f.version for f in FORMATS.values()}) == 4


# ---- 选材料 ----
def test_all_facts_go_to_the_outline_when_there_are_few(seed):
    """以前只取最像的 5 条，最有用的那条没给模型。"""
    for i in range(20):
        add_fact(B, f"呼噜蓝 S3 的配件编号 {i} 可以单独买", "spec", "手册", **P)
    m = seed()
    write()
    assert all(f in m.asked[0][1] for f in FACTS)
    assert draft()["material"] == {"total": 24, "given": 24, "conflicts": 0}


def test_what_is_left_out_is_counted(seed, monkeypatch):
    monkeypatch.setattr(generator, "FACT_LIMIT", 3)
    monkeypatch.setattr(generator, "rank", lambda q, texts, k: [(1.0, 3), (0.9, 0)])  # 不看这台机器装没装向量模型
    m = seed()
    write()
    assert draft()["material"] == {"total": 4, "given": 3, "conflicts": 0}
    assert FACTS[3] in m.asked[0][1]  # 最相关的那条先给


def test_facts_in_conflict_are_not_used(seed):
    col("brand_facts").update_one({"fact": FACTS[1]}, {"$set": {"conflict_flag": True}})
    m = seed(plan={**PLAN, "points": PLAN["points"][:2]}, write={**TEXT, "body": [*BODY[:3], BODY[3].replace("价格是 2299 元。", "")]})
    assert write()["status"] == "approved"
    assert FACTS[1] not in m.asked[0][1] and draft()["material"] == {"total": 4, "given": 3, "conflicts": 1}


# ---- 改稿 ----
def _unsupported(quote):
    return {"problems": [{"kind": "没有依据", "quote": quote, "fact": None, "why": "事实里没有", "fix": "删掉"}]}


def test_problems_from_both_sides_are_fixed_in_one_round(seed):
    bad = {**TEXT, "body": [*BODY[:3], BODY[3] + "噪音只有 55 分贝，声音小到不影响睡觉。"]}
    m = seed(write=bad, critic=[_unsupported("声音小到不影响睡觉"), OK])
    assert write()["status"] == "approved"
    assert m.steps == ["plan", "write", "critic", "revise", "critic"]
    asked = m.asked[3][1]
    assert "55" in asked and "声音小到不影响睡觉" in asked
    d = draft()
    assert d["round"] == 1 and "55" not in "".join(d["body_paragraphs"])


def test_stops_after_two_rounds_and_is_not_a_draft_to_review(seed):
    bad = {**TEXT, "body": [*BODY[:3], BODY[3] + "噪音只有 55 分贝。"]}
    m = seed(write=bad, revise=bad)
    r = write()
    assert r["status"] == "failed" and "55" in "".join(r["reasons"])
    assert m.steps.count("revise") == 2 and m.steps.count("write") == 1
    d = draft()
    assert d["status"] == "failed" and not d.get("body_paragraphs") and "open_key" not in d
    assert [s["step"] for s in d["steps"]].count("check") == 3  # 三版的意见都留着给人看


def test_a_person_can_finish_a_failed_draft(seed):
    from geo.content.review import EditRejected, ReviewError, edit_draft, last_text, review_draft
    bad = {**TEXT, "body": [*BODY[:3], BODY[3] + "噪音只有 55 分贝。"]}
    seed(write=bad, revise=bad)
    write()
    d, me = draft(), {"username": "ed", "role": "editor"}
    left = last_text(d)
    assert "55" in "".join(left["body_paragraphs"])
    with pytest.raises(EditRejected, match="55"):  # 原样存不行，数字没有依据
        edit_draft(d, left, 1, me)
    fixed = {**left, "body_paragraphs": [p.replace("噪音只有 55 分贝。", "") for p in left["body_paragraphs"]]}
    assert edit_draft(d, fixed, 1, me)["rev"] == 2
    d = draft()
    assert d["status"] == "approved" and d["used_fact_ids"] and not d["publishable"] and last_text(d) is None
    review_draft(d, "editor", True, "", 2, me)
    assert review_draft(d, "fact", True, "", 2, {"username": "fa", "role": "fact_reviewer"})["publishable"]
    col("content_drafts").update_one({}, {"$set": {"status": "pending_fact"}})
    with pytest.raises(ReviewError):  # 缺事实的要先补资料
        edit_draft(draft(), left, 2, me)


def test_a_person_can_write_from_scratch_when_the_model_gave_nothing(seed):
    from geo.content.review import EditRejected, edit_draft, last_text
    seed(plan=LLMError("LLM HTTP 503"))
    write()
    d, me = draft(), {"username": "ed", "role": "editor"}
    assert last_text(d) == {"title": "", "summary": "", "body_paragraphs": []}
    with pytest.raises(EditRejected):
        edit_draft(d, {"title": "", "summary": "", "body_paragraphs": BODY}, 1, me)
    edit_draft(d, {"title": TEXT["title"], "summary": TEXT["summary"], "body_paragraphs": [*BODY, FORMATS["qa"].sign.format(brand=B)]}, 1, me)
    assert draft()["status"] == "approved" and len(draft()["used_fact_ids"]) == len(FACTS)


@pytest.mark.parametrize("out", [[{"kind": "没有依据", "quote": "鼻子敏感的人也少吸一口灰", "why": ["事实里没有"], "fact": "无", "fix": None}],
                                 {"problems": [{"kind": "没有依据", "quote": "鼻子敏感的人也少吸一口灰", "why": "事实里没有"}, "其他没有"]}])
def test_critic_answers_in_a_slightly_different_shape_still_count(seed, out):
    m = seed(critic=[out, OK])
    assert write()["status"] == "approved" and m.steps == ["plan", "write", "critic", "revise", "critic"]


def test_a_fact_the_critic_says_is_missed_is_given_to_the_rewrite(seed):
    plan = {**PLAN, "best": [], "points": [{"say": "吸力", "facts": [1]}, {"say": "价格和集尘", "facts": [2, 3]}]}
    missed = {"problems": [{"kind": "漏了要紧的", "quote": "", "fact": 4, "why": "养猫最怕缠毛", "fix": "放到开头"}]}
    m = seed(plan=plan, critic=[missed, OK])
    assert write()["status"] == "approved"
    assert FACTS[3] not in m.asked[1][1] and FACTS[3] in m.asked[3][1].split("只能用这些事实")[1]
    assert len(draft()["used_fact_ids"]) == 4


def test_missed_facts_are_only_asked_for_once(seed):
    """真模型每一轮都能再想起一条「漏了的」，两轮就这样用完了。第一版说过一次，后面只当提示。"""
    def missed(n):
        return {"problems": [{"kind": "漏了要紧的", "quote": "", "fact": n, "why": "要写上", "fix": ""}]}
    m = seed(critic=[missed(3), missed(2)])
    assert write()["status"] == "approved" and m.steps.count("revise") == 1
    assert any(FACTS[1] in t for t in draft()["tips"])


def test_wording_advice_is_passed_on_when_a_rewrite_is_needed_anyway(seed):
    odd = {"kind": "不通顺", "quote": "日常少一道活", "fact": None, "why": "有点绕", "fix": ""}
    m = seed(critic=[{"problems": [*_unsupported("鼻子敏感的人也少吸一口灰")["problems"], odd]}, OK])
    write()
    assert "有点绕" in next(u for s, u in m.asked if s == "revise")


def test_made_up_quotes_from_the_critic_are_ignored(seed):
    seed(critic=_unsupported("这句话稿子里没有"))
    assert write()["status"] == "approved" and draft()["round"] == 0


ODD = {"problems": [{"kind": "不通顺", "quote": "日常少一道活", "fact": None, "why": "有点绕", "fix": ""}]}


def test_wording_is_polished_once_and_does_not_block(seed):
    m = seed(critic=ODD)
    assert write()["status"] == "approved" and m.steps.count("revise") == 1
    assert "有点绕" in next(u for s, u in m.asked if s == "revise")
    assert any("日常少一道活" in t for t in draft()["tips"])


def test_a_polish_that_makes_it_worse_is_thrown_away(seed):
    """第一版没有毛病，只是有句话别扭。改完多出一个假数字，就用回第一版。"""
    m = seed(critic=[ODD, OK], revise={**TEXT, "body": [*BODY[:3], BODY[3] + "续航 999 分钟。"]})
    assert write()["status"] == "approved" and m.steps.count("revise") == 1
    d = draft()
    assert "999" not in "".join(d["body_paragraphs"]) and d["round"] == 0


def test_a_table_gets_the_line_that_makes_it_a_table(seed):
    """真模型常漏掉表头下面那一行，发到支持 Markdown 的网站上就不是表格了。"""
    table = "| 项目 | 参数 |\n| 吸力 | 6000Pa |\n| 售价 | 2299 元 |"
    seed(write={**TEXT, "body": [*BODY, table]})
    write()
    assert "| 项目 | 参数 |\n| --- | --- |\n| 吸力 | 6000Pa |" in draft()["body_paragraphs"][4]


# ---- 写不了 ----
def test_a_single_value_is_not_split_into_characters(seed):
    """真模型会把只有一条的列表写成一句话或一个数字。"""
    seed(plan={**PLAN, "choose": "先看滚刷是不是防缠绕", "points": [{"say": "滚刷不缠毛", "facts": 4}, *PLAN["points"][1:]]})
    write()
    out = draft()["steps"][0]["out"]
    assert out["choose"] == ["先看滚刷是不是防缠绕"] and len(out["points"]) == 3


def test_missing_key_facts_stop_before_writing(seed):
    m = seed(plan={**PLAN, "can_answer": False, "answer": "", "points": [], "missing": [{"need": "S3 工作噪音（分贝）", "why": "怕吓到猫"}]})
    r = write()
    assert r["status"] == "pending_fact" and "S3 工作噪音（分贝）" in r["reasons"][0] and m.steps == ["plan"]
    [p] = col("pending_facts").find()
    assert (p["need"], p["why"], p["question_id"], p["format"], p["source"]) == ("S3 工作噪音（分贝）", "怕吓到猫", "q1", "qa", "draft")
    assert not draft().get("body_paragraphs")


def test_nice_to_have_facts_are_listed_while_the_draft_is_written(seed):
    seed(plan={**PLAN, "missing": [{"need": "S3 工作噪音（分贝）", "why": "怕吓到猫"}]})
    assert write()["status"] == "approved"
    assert col("pending_facts").count_documents({"need": "S3 工作噪音（分贝）", "status": "pending"}) == 1


def test_no_facts_or_question_is_told_at_once(seed, monkeypatch):
    m = seed()
    col("brand_facts").delete_many({})
    r = generator.queue_draft("g1", "qa", "", **P)
    assert r["status"] == "pending_fact" and "没有" in r["message"] and Q in col("pending_facts").find_one({})["need"]
    col("questions").delete_many({})
    assert "找不到" in generator.queue_draft("g1", "compare", "", **P)["message"]
    assert col("pending_facts").count_documents({}) == 1  # 找不到问题不是客户能补的资料
    assert not m.asked


@pytest.mark.parametrize("step", ["plan", "write", "critic", "revise"])
@pytest.mark.parametrize("out", [LLMError("LLM HTTP 503"), [], {}, {"title": "", "body": []}, "好"])
def test_broken_model_answers_are_never_passed_off_as_a_draft(seed, step, out):
    bad = {**TEXT, "body": [*BODY[:3], BODY[3] + "噪音只有 55 分贝。"]}
    m = seed(**({"write": bad} if step == "revise" else {}), **{step: out})
    r = write()
    assert r["status"] == "failed" and "再写一次" in r["reasons"][0]
    assert m.steps.count(step) == 2  # 同一步最多问两次
    assert not col("pending_facts").count_documents({})  # 模型没答好，不等于缺事实


def test_one_bad_answer_is_asked_again(seed):
    m = seed(write=[{"title": "半截"}, TEXT])
    assert write()["status"] == "approved" and m.steps == ["plan", "write", "write", "critic"]


# ---- 放在后台 ----
def test_the_same_question_and_format_is_not_written_twice(seed):
    seed()
    generator.queue_draft("g1", "qa", "", **P)
    with pytest.raises(JobError, match="正在写"):
        generator.queue_draft("g1", "qa", "", **P)
    assert generator.queue_draft("g1", "product", "", **P)["status"] == "queued"


def test_writing_again_after_a_failure_reuses_the_row(seed):
    seed(plan=LLMError("断了"))
    first = write()
    seed()
    again = write()
    assert first["draft_id"] == again["draft_id"] and draft()["status"] == "approved" and draft()["last_reasons"] == []
    assert write()["draft_id"] != again["draft_id"]  # 写成的稿不会被新的盖掉
    assert col("content_drafts").count_documents({}) == 2


def test_an_interrupted_draft_is_taken_over(seed):
    seed()
    generator.queue_draft("g1", "qa", "", **P)
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    col("content_drafts").update_one({}, {"$set": {"status": "writing", "lease_owner": "dead", "lease_until": past, "tries": 1}})
    assert generator.work_once("w2") is True
    assert draft()["status"] == "approved" and generator.work_once("w2") is False


def test_a_draft_being_written_elsewhere_is_left_alone(seed):
    seed()
    generator.queue_draft("g1", "qa", "", **P)
    col("content_drafts").update_one({}, {"$set": {"status": "writing", "lease_owner": "w1", "lease_until": datetime.now(timezone.utc) + timedelta(minutes=1)}})
    assert generator.work_once("w2") is False


def test_a_draft_that_keeps_breaking_does_not_stay_writing_forever(seed):
    seed()
    generator.queue_draft("g1", "qa", "", **P)
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    col("content_drafts").update_one({}, {"$set": {"status": "writing", "lease_owner": "dead", "lease_until": past, "tries": 3}})
    generator.work_once("w2")
    assert draft()["status"] == "failed" and "断" in draft()["last_reasons"][0]


@pytest.mark.parametrize("change", [{"$set": {"deleted_at": datetime(2026, 12, 23)}}, {"$set": {"lease_owner": "w9"}}])
def test_a_deleted_or_taken_over_draft_is_not_written_into(seed, monkeypatch, change):
    m = seed()

    def interrupted(system, user):
        if "只定提纲" not in user:
            col("content_drafts").update_one({}, change)
        return m(system, user)
    generator.queue_draft("g1", "qa", "", **P)
    monkeypatch.setattr(generator, "complete_json", interrupted)
    generator.work_once("w1")
    assert draft()["status"] == "writing" and m.steps == ["plan", "write"]


def test_the_worker_renews_and_writes_drafts(seed, monkeypatch):
    from geo.jobs import worker
    seed()
    generator.queue_draft("g1", "qa", "", **P)
    col("content_drafts").update_one({}, {"$set": {"lease_owner": "w1", "lease_until": datetime(2026, 1, 1)}})
    store.renew("w1")
    assert draft()["lease_until"] > datetime(2026, 12, 1)
    assert worker.work_once("w1") is True and draft()["status"] == "approved"


# ---- 接口 ----
@pytest.fixture
def api(seed):
    seed()
    for name, role in (("ed", "editor"), ("op", "operator"), ("fr", "fact_reviewer")):
        col("users").insert_one({"user_id": name, "username": name, "role": role, "products": [PID], "password_hash": hash_password("pw")})
    with TestClient(app) as c:
        tokens = {}

        def call(method, path, user="ed", **kw):
            if user not in tokens:
                tokens[user] = c.post("/api/auth/login", json={"username": user, "password": "pw"}).json()["token"]
            return c.request(method, "/api" + path, params={**P, **kw.pop("params", {})}, headers={"Authorization": f"Bearer {tokens[user]}"}, **kw)
        yield call


def test_the_page_only_queues(api):
    r = api("POST", "/content/generate", params={"gap_id": "g1", "format": "product", "site": "zhihu"})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    [d] = api("GET", "/content/drafts").json()
    assert (d["status"], d["format"], d["site"], d["stage"]) == ("queued", "product", "zhihu", "排队") and "steps" not in d
    assert api("POST", "/content/generate", params={"gap_id": "g1", "format": "product"}).status_code == 409
    generator.work_once("w1")
    detail = api("GET", f"/content/drafts/{d['draft_id']}").json()
    assert detail["steps"][0]["out"]["answer"] == PLAN["answer"] and detail["status"] == "approved"
    assert {f["fact"] for f in detail["step_facts"]} == set(FACTS)


def test_formats_and_sites_to_choose_from(api):
    r = api("GET", "/content/formats").json()
    assert {f["id"] for f in r["formats"]} == set(FORMATS) and r["worker_alive"] is False
    assert {"zhihu"} <= {s["site_id"] for s in r["sites"]} and all(s["publish"] != "no" for s in r["sites"])


@pytest.mark.parametrize("params", [{"format": "poem"}, {"format": "qa", "site": "no-such-site"}])
def test_unknown_format_or_site_is_refused(api, params):
    assert api("POST", "/content/generate", params={"gap_id": "g1", **params}).status_code == 422
    assert not col("content_drafts").count_documents({})


def test_a_draft_not_finished_cannot_be_reviewed_or_edited(api):
    did = api("POST", "/content/generate", params={"gap_id": "g1"}).json()["draft_id"]
    assert api("POST", f"/content/drafts/{did}/review", json={"kind": "editor", "ok": True, "rev": 1}).status_code == 409
    assert api("PUT", f"/content/drafts/{did}", json={"rev": 1, "title": "甲", "summary": "", "body_paragraphs": ["乙"]}).status_code == 409


def test_deleting_a_queued_draft_lets_you_start_again(api):
    did = api("POST", "/content/generate", params={"gap_id": "g1"}).json()["draft_id"]
    assert api("DELETE", f"/content/{did}").json()["ok"]
    assert generator.work_once("w1") is False
    assert api("POST", "/content/generate", params={"gap_id": "g1"}).json()["status"] == "queued"


def test_edits_by_hand_go_through_the_same_checks(api):
    api("POST", "/content/generate", params={"gap_id": "g1"})
    generator.work_once("w1")
    d = draft()
    body = d["body_paragraphs"]

    def put(paras):
        return api("PUT", f"/content/drafts/{d['draft_id']}", json={"rev": 1, "title": d["title"], "summary": d["summary"], "body_paragraphs": paras})
    for paras, why in (([body[0] + "噪音只有 55 分贝。", *body[1:]], "55"), ([body[0] + "我们比同类产品更安静。", *body[1:]], "别的品牌"),
                       ([body[0] + "亲测好用。", *body[1:]], "冒充"), (body[:-1], "品牌方"), ([body[0], body[-1]], "字")):
        r = put(paras)
        assert r.status_code == 422 and why in r.json()["detail"], paras
    assert put([body[0].replace("可以选", "合适"), *body[1:]]).status_code == 200


def test_names_seen_in_answers_cannot_be_written_about(seed):
    col("scores").insert_one({"dimensions": {"rank_pr": {"order": ["云帚", B]}}, **P})
    bad = {**TEXT, "body": [*BODY[:3], BODY[3] + "云帚的滚刷容易缠毛。"]}
    m = seed(write=bad)
    assert write()["status"] == "approved" and "云帚" in m.asked[3][1] and "云帚" not in "".join(draft()["body_paragraphs"])
