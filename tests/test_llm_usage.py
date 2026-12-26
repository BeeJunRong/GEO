"""模型花费、每月上限和备用模型（docs/28 §10）。模型服务都是假的，不产生费用。"""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.config import get_settings
from geo.content import generator
from geo.db import col
from geo.llm import client as llm
from geo.llm import models, usage
from geo.pipeline import run

MAIN, SPARE, THIRD = "http://10.0.0.1/v1", "http://10.0.0.2/v1", "http://10.0.0.3/v1"
USED = {"prompt_tokens": 1_000_000, "completion_tokens": 500_000}


@pytest.fixture()
def service(monkeypatch):
    """假的模型服务。does[主机] 是 (状态码, 用量) 或要抛的错；asked 按先后记下问了谁、问的哪个模型、带的什么密钥。"""
    class Fake:
        does: dict = {}
        asked: list = []

    fake = Fake()
    fake.does, fake.asked = {}, []

    def handler(request):
        body = json.loads(request.content or b"{}")
        fake.asked.append((request.url.host, body.get("model"), request.headers.get("Authorization")))
        act = fake.does.get(request.url.host, (200, USED))
        if isinstance(act, Exception):
            raise act
        status, used = act
        if body.get("stream"):
            text = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in ("甲", "乙"))
            return httpx.Response(status, text=text + "data: [DONE]\n\n")
        return httpx.Response(status, json={"choices": [{"message": {"content": '{"ok": true}'}}], **({"usage": used} if used else {})})
    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)}))
    monkeypatch.setattr(get_settings(), "llm_allowed_hosts", "private,api.example.com")
    return fake


def setup(month_cap=None, price=(2.0, 8.0), backups=(SPARE,)):
    col("settings").update_one({"_id": "llm"}, {"$set": {
        "base_url": MAIN, "model": "main", "api_key": "k-main", "price_in": price and price[0], "price_out": price and price[1], "price_model": "main", "month_cap": month_cap,
        "backups": [{"id": f"b{i}", "base_url": b, "model": f"spare{i}", "api_key": f"k-{i}", "price_in": 1.0, "price_out": 1.0} for i, b in enumerate(backups)]}}, upsert=True)


def ask(purpose="write", pid="p1", **kw):
    with usage.about(purpose, pid):
        return llm.complete_json("你好", "问题", **kw)


def hosts(service):
    return [a[0] for a in service.asked]


# ---- 记账 ----

def test_every_call_is_added_up_by_day_purpose_brand_and_model(service):
    setup()
    ask()
    ask()
    ask("questions", "p2")
    (write,) = col("llm_usage").find({"purpose": "write"})
    assert (write["calls"], write["input_tokens"], write["output_tokens"], write["cost"]) == (2, 2_000_000, 1_000_000, 12.0)
    assert (write["product_id"], write["model"], write["guessed"], write["no_price"]) == ("p1", "main", 0, 0)
    assert usage.spent() == 18.0


def test_nothing_of_the_text_is_kept(service):
    setup()
    ask()
    assert "你好" not in str(list(col("llm_usage").find())) and "问题" not in str(list(col("llm_usage").find()))


def test_missing_usage_is_guessed_and_says_so(service):
    setup()
    service.does["10.0.0.1"] = (200, None)
    ask()
    row = col("llm_usage").find_one()
    assert row["guessed"] == 1 and row["input_tokens"] == 4 and row["output_tokens"] > 0


def test_model_without_a_price_is_free_only_when_it_is_ours(service):
    setup(price=None)
    ask()
    assert col("llm_usage").find_one()["no_price"] == 0
    col("settings").update_one({"_id": "llm"}, {"$set": {"base_url": "https://api.example.com/v1"}})
    ask("ask")
    row = col("llm_usage").find_one({"purpose": "ask"})
    assert row["no_price"] == 1 and row["cost"] == 0


def test_price_belongs_to_the_model_it_was_entered_for(service):
    setup()
    col("settings").update_one({"_id": "llm"}, {"$set": {"model": "newer"}})
    ask()
    assert col("llm_usage").find_one()["cost"] == 0


def test_timed_out_call_is_counted_as_failed(service):
    setup(backups=())
    service.does["10.0.0.1"] = httpx.ReadTimeout("慢")
    with pytest.raises(llm.LLMError):
        ask()
    row = col("llm_usage").find_one()
    assert (row["calls"], row["failed"], row["guessed"]) == (1, 1, 1)


def test_streamed_answer_is_counted_with_its_purpose(service):
    setup()
    with usage.about("ask", "p1"):
        pieces = llm.stream_chat("你好", "问题")
    assert list(pieces) == ["甲", "乙"], "取的时候已经不在 about 里面了"
    row = col("llm_usage").find_one()
    assert (row["purpose"], row["product_id"], row["output_tokens"]) == ("ask", "p1", 2)


def test_reader_leaving_halfway_is_still_counted(service):
    setup()
    pieces = llm.stream_chat("你好", "问题")
    next(pieces)
    pieces.close()
    assert col("llm_usage").count_documents({}) == 1


# ---- 上限 ----

def test_calls_stop_at_the_cap(service):
    setup(month_cap=6.0)
    ask()
    before = llm.service_failures()[0]
    with pytest.raises(llm.LLMError, match="到了上限 6 元"):
        ask()
    with pytest.raises(llm.LLMError, match="上限"):
        list(llm.stream_chat("你好", "问题"))
    assert len(service.asked) == 1
    assert llm.service_failures()[0] > before, "打分靠它停下来，不能照样出分"


def test_last_month_does_not_count(service):
    setup(month_cap=6.0)
    ask()
    col("llm_usage").update_many({}, {"$set": {"month": "2020-01"}})
    assert ask() == {"ok": True}


def test_queued_drafts_wait_instead_of_failing(service, monkeypatch):
    sent = []
    monkeypatch.setattr(generator, "send_alert", lambda *a: sent.append(a))
    setup(month_cap=1.0)
    ask()
    col("content_drafts").insert_one({"draft_id": "d1", "product_id": "p1", "status": "queued", "stage": "排队", "tries": 0})
    assert generator.work_once("w") is False and generator.work_once("w") is False
    d = col("content_drafts").find_one()
    assert d["status"] == "queued" and "上限" in d["stage"] and d["tries"] == 0
    assert len(sent) == 1, "同一批只提醒一次"


def test_scoring_says_the_cap_was_reached(monkeypatch):
    monkeypatch.setattr(run, "valid_snapshots", lambda q: [({"_id": i}, {}) for i in range(3)])
    monkeypatch.setattr(run, "needs_scoring", lambda *a: True)
    monkeypatch.setattr(run, "load_scoring_inputs", lambda pid: ("甲", [], {}))
    monkeypatch.setattr(run, "score_and_store", lambda *a, **k: llm._count_failure(False))
    monkeypatch.setattr(usage, "blocked", lambda: "到了上限")
    with pytest.raises(run.ModelDown, match="到了上限"):
        run._score_step("formal", "doubao", "p1")


# ---- 备用模型 ----

@pytest.mark.parametrize("down", [httpx.ConnectError("拒绝"), (401, None), (402, None), (404, None), (429, None), (503, None)])
def test_backup_answers_when_the_main_one_is_down(service, down):
    setup()
    service.does["10.0.0.1"] = down
    before = llm.service_failures()
    assert ask() == {"ok": True}
    assert service.asked[-1] == ("10.0.0.2", "spare0", "Bearer k-0") and llm.last_model() == "spare0"
    assert llm.service_failures() == before
    ask()
    assert hosts(service) == ["10.0.0.1", "10.0.0.2", "10.0.0.2"], "刚调不通的先不问"


def test_main_one_is_asked_again_after_a_rest(service, monkeypatch):
    setup()
    service.does["10.0.0.1"] = (503, None)
    ask()
    service.does.clear()
    monkeypatch.setattr(llm, "_resting", {k: 0 for k in llm._resting})
    ask()
    assert hosts(service)[-1] == "10.0.0.1"


def test_everything_down_fails_once_with_the_last_reason(service):
    setup(backups=(SPARE, THIRD))
    for h, code in (("10.0.0.1", 401), ("10.0.0.2", 429), ("10.0.0.3", 503)):
        service.does[h] = (code, None)
    before = llm.service_failures()[0]
    with pytest.raises(llm.LLMError, match="503"):
        ask()
    assert hosts(service) == ["10.0.0.1", "10.0.0.2", "10.0.0.3"] and llm.service_failures()[0] == before + 1


@pytest.mark.parametrize("purpose", ["score", "reply", "other"])
def test_scoring_and_comments_never_switch(service, purpose):
    """同一轮换了模型，分数不能前后比；评论只能给本机或内网的模型看。"""
    setup()
    service.does["10.0.0.1"] = (503, None)
    with pytest.raises(llm.LLMError):
        ask(purpose)
    assert hosts(service) == ["10.0.0.1"]


def test_bad_request_is_not_a_reason_to_switch(service):
    setup()
    service.does["10.0.0.1"] = (400, None)
    with pytest.raises(llm.LLMError, match="400"):
        ask()
    assert hosts(service) == ["10.0.0.1"]


def test_no_time_left_means_no_switch_but_next_time_starts_with_the_backup(service):
    """网页请求最多等 600 秒，超时以后再等一个就超了。"""
    setup()
    service.does["10.0.0.1"] = httpx.ReadTimeout("慢")
    with pytest.raises(llm.LLMError):
        ask(timeout=llm.SWITCH_LEFT_S - 1)
    assert hosts(service) == ["10.0.0.1"]
    ask()
    assert hosts(service)[-1] == "10.0.0.2"


def test_backup_no_longer_on_the_list_is_not_used(service, monkeypatch):
    setup(backups=("https://api.example.com/v1",))
    monkeypatch.setattr(get_settings(), "llm_allowed_hosts", "private")
    service.does["10.0.0.1"] = (503, None)
    with pytest.raises(llm.LLMError, match="503"):
        ask()
    assert hosts(service) == ["10.0.0.1"]


def test_stream_switches_before_the_first_word(service):
    setup()
    service.does["10.0.0.1"] = (503, None)
    with usage.about("ask"):
        assert list(llm.stream_chat("你好", "问题")) == ["甲", "乙"]
    assert hosts(service) == ["10.0.0.1", "10.0.0.2"]


# ---- 设置 ----

@pytest.fixture()
def admin(service):
    with TestClient(app) as c:
        token = c.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


def put(c, want=200, **b):
    r = c.put("/api/settings/llm", json=b)
    assert r.status_code == want, r.text
    return r.json()


def test_settings_keep_prices_cap_and_backups_and_hide_keys(admin):
    out = put(admin, base_url=MAIN, model="main", api_key="sk-main-secret-1234", price_in=2, price_out=8, month_cap=100,
              backups=[{"base_url": SPARE, "model": "s", "api_key": "sk-spare-secret-5678"}])
    assert (out["price_in"], out["price_out"], out["month_cap"]) == (2, 8, 100)
    (b,) = out["backups"]
    assert b["api_key_masked"] == "sk-spa…5678" and "secret" not in json.dumps(out)
    out = put(admin, backups=[{"id": b["id"], "base_url": SPARE, "model": "s2"}])
    saved = col("settings").find_one({"_id": "llm"})
    assert saved["backups"][0]["api_key"] == "sk-spare-secret-5678" and out["backups"][0]["model"] == "s2" and out["price_in"] == 2
    assert put(admin, month_cap=None)["month_cap"] is None
    assert put(admin, backups=[])["backups"] == []


def test_key_does_not_follow_to_a_new_address(admin):
    (b,) = put(admin, backups=[{"base_url": SPARE, "model": "s", "api_key": "sk-spare-secret-5678"}])["backups"]
    put(admin, backups=[{"id": b["id"], "base_url": THIRD, "model": "s"}])
    assert col("settings").find_one({"_id": "llm"})["backups"][0]["api_key"] == ""


@pytest.mark.parametrize("bad, said", [
    ({"price_in": 1}, "一起填"), ({"price_in": -1, "price_out": 1}, "0 以上"), ({"month_cap": -5}, "0 以上"),
    ({"backups": [{"base_url": "", "model": "s"}]}, "都要填"), ({"backups": [{"base_url": "https://else.example/v1", "model": "s"}]}, "允许名单"),
    ({"backups": [{"base_url": SPARE, "model": "s"}] * 4}, "最多 3 个"),
    ({"month_cap": 10, "backups": [{"base_url": "https://api.example.com/v1", "model": "cloud"}]}, "cloud"),
    ({"month_cap": 10, "base_url": "https://api.example.com/v1", "model": "big"}, "big")])
def test_settings_refuse_what_cannot_work(admin, bad, said):
    assert said in put(admin, 422, **bad)["detail"]
    assert not col("settings").find_one({"_id": "llm"})


def test_changing_the_model_under_a_cap_needs_a_new_price(admin):
    put(admin, base_url="https://api.example.com/v1", model="big", price_in=1, price_out=2, month_cap=10)
    assert "bigger" in put(admin, 422, model="bigger")["detail"]
    put(admin, model="bigger", price_in=3, price_out=6)


def test_usage_page_adds_up_and_is_for_the_admin(admin):
    col("products").insert_one({"product_id": "p1", "name": "云杉"})
    setup(month_cap=50.0)
    ask()
    ask("ask", "gone")
    ask("score", None)
    out = admin.get("/api/settings/llm/usage").json()
    assert out["total"]["cost"] == 18 and out["cap"] == 50 and out["blocked"] == ""
    assert {r["name"] for r in out["by_product"]} == {"云杉", "已删除的品牌", "不分品牌"}
    assert {r["name"] for r in out["by_purpose"]} == {"写稿", "知识库问答", "打分"}
    assert admin.get("/api/settings/llm/usage?month=2020-01").json()["total"]["calls"] == 0
    assert admin.get("/api/settings/llm/usage?month=x").status_code == 422
    admin.post("/api/settings/users", json={"username": "yy", "password": "long-enough-pw-1", "role": "operator", "products": []})
    t = admin.post("/api/auth/login", json={"username": "yy", "password": "long-enough-pw-1"}).json()["token"]
    assert admin.get("/api/settings/llm/usage", headers={"Authorization": f"Bearer {t}"}).status_code == 403


def test_probe_tries_the_backups_too(admin, service):
    setup()
    service.does["10.0.0.2"] = (503, None)
    out = admin.post("/api/settings/llm/probe").json()
    assert out["ok"] is True and [(b["model"], b["ok"]) for b in out["backups"]] == [("spare0", False)]


def test_view_falls_back_to_the_env_file(service, monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_base_url", MAIN)
    monkeypatch.setattr(get_settings(), "llm_model", "env-model")
    assert models.view()["model"] == "env-model" and models.view()["price_in"] is None
