"""客户留言：读者填表、同意才收、知道哪篇文章带来的、到期抹掉（docs/32 §1）。品牌和人都是虚构的。"""
from __future__ import annotations

import io
from datetime import timedelta

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.db import col
from geo.publish import links
from geo.work import leads
from tests.test_publish import NOW, PID, account, alerts, api, draft, keys, run, skip_gap, task  # noqa: F401

FORM = {"title": "问问云杉水杯", "intro": "一个工作日内回复", "owner": "云杉公司", "contact": "privacy@yunshan.example", "public_url": "https://geo.example.com", "keep_days": 90}
GOOD = {"name": "王女士", "contact": "13800000000", "message": "大杯能装多少？", "agree": "1"}
P = {"product_id": PID}


@pytest.fixture()
def form(api):  # noqa: F811
    fid = api("POST", "/leads/forms", "op", json={**P, **FORM})["form_id"]
    return col("lead_forms").find_one({"form_id": fid})


@pytest.fixture()
def reader():
    return TestClient(app)


def send(reader, form, want=200, **more):  # noqa: F811
    r = reader.post("/api/form", data={"k": form["key"], **GOOD, **more})
    assert r.status_code == want, r.text
    return r.text


def board(api, user="op"):  # noqa: F811
    return api("GET", "/leads", user, params=P)


def test_reader_sees_who_uses_it_and_for_how_long(reader, form):
    r = reader.get("/api/form", params={"k": form["key"]})
    assert r.status_code == 200 and "云杉公司" in r.text and "90 天" in r.text and "privacy@yunshan.example" in r.text
    assert "<script" not in r.text and "script" not in r.headers["content-security-policy"] and "x-frame-options" not in r.headers


def test_message_is_kept_with_the_words_the_reader_agreed_to(api, reader, form):  # noqa: F811
    assert "收到了" in send(reader, form)
    [x] = board(api)["leads"]
    assert (x["name"], x["contact"], x["message"], x["status"]) == ("王女士", "13800000000", "大杯能装多少？", "new")
    assert "90 天" in col("leads").find_one()["agreed_to"]


@pytest.mark.parametrize("more, said", [({"agree": ""}, "要勾选同意"), ({"contact": "138"}, "联系方式不完整"), ({"contact": " "}, "联系方式不完整"), ({"message": "长" * 1001}, "太长")])
def test_bad_ones_are_refused_and_what_was_typed_stays(reader, form, more, said):
    page = send(reader, form, 422, **more)
    assert said in page and "王女士" in page and not col("leads").count_documents({})


def test_what_readers_type_is_never_run_as_html(reader, form):
    page = send(reader, form, 422, name="<b>'\"x", contact="", message="</textarea><script>1</script>")
    assert "<b>" not in page and "<script" not in page and "&lt;script&gt;" in page


def test_machines_and_double_clicks_leave_nothing_extra(reader, form):
    assert "收到了" in send(reader, form, website="http://spam.example") and not col("leads").count_documents({})
    send(reader, form)
    send(reader, form)
    assert col("leads").count_documents({}) == 1


def test_flood_is_stopped(reader, form, monkeypatch):
    monkeypatch.setattr(leads, "BURST", 2)
    for n in range(2):
        send(reader, form, message=f"第 {n} 条")
    assert "过一会儿" in send(reader, form, 429, message="第三条") and col("leads").count_documents({}) == 2


@pytest.mark.parametrize("change", [{"on": False}, {"deleted_at": NOW}])
def test_closed_form_takes_nothing(reader, form, change):
    col("lead_forms").update_one({}, {"$set": change})
    assert reader.get("/api/form", params={"k": form["key"]}).status_code == 404
    send(reader, form, 404)
    assert not col("leads").count_documents({})


def test_unknown_key_and_deleted_brand(reader, form):
    assert reader.get("/api/form").status_code == 404 and reader.get("/api/form", params={"k": "nope"}).status_code == 404
    col("products").update_one({"product_id": PID}, {"$set": {"deleted_at": NOW}})
    send(reader, form, 404)


def published(draft_id="d1", pid=PID):
    col("publish_records").insert_one({"record_id": f"r-{draft_id}", "draft_id": draft_id, "product_id": pid, "published_url": f"https://yunshan.example/{draft_id}", "published_at": NOW, "content": {"title": f"文章 {draft_id}"}})


def test_counts_which_article_brought_it(api, reader, form):  # noqa: F811
    published()
    published("d9", "someone-else")
    send(reader, form, a="d1")
    send(reader, form, a="d1", message="再问一句")
    send(reader, form, a="d9", message="别家的编号", r="https://www.yunshan.example/cup?u=1")
    send(reader, form, a="{$ne: 1}", message="乱写的")
    first = board(api)
    assert first["sources"][0]["name"] == "文章 d1" and {s["name"]: s["n"] for s in first["sources"]} == {"文章 d1": 2, "网站 www.yunshan.example": 1, "直接打开的": 1}
    won = next(x for x in first["leads"] if x["message"] == "再问一句")
    api("PUT", f"/leads/{won['lead_id']}", "op", json={"status": "won", "note": "下了 20 个"})
    after = board(api)
    assert (after["sources"][0]["won"], next(x for x in after["leads"] if x["lead_id"] == won["lead_id"])["note"]) == (1, "下了 20 个")


def test_junk_is_not_counted(api, reader, form):  # noqa: F811
    send(reader, form)
    api("PUT", f"/leads/{board(api)['leads'][0]['lead_id']}", "op", json={"status": "junk"})
    assert board(api)["sources"] == []


def test_erase_leaves_only_the_count(api, reader, form):  # noqa: F811
    send(reader, form)
    lid = board(api)["leads"][0]["lead_id"]
    api("PUT", f"/leads/{lid}", "op", json={"note": "王女士说周三来"})
    api("DELETE", f"/leads/{lid}", "op")
    assert "王女士" not in str(col("leads").find_one()) and "13800000000" not in str(col("leads").find_one())
    out = board(api)
    assert out["leads"][0]["erased"] and out["sources"][0]["n"] == 1
    assert "已经抹掉" in api("PUT", f"/leads/{lid}", "op", 409, json={"note": "x"})["detail"]
    assert "王女士" not in str(list(col("audit_logs").find({})))


def test_old_ones_are_erased_even_when_the_brand_is_in_the_trash(reader, form):
    send(reader, form)
    send(reader, form, message="新来的")
    col("leads").update_one({"message": "大杯能装多少？"}, {"$set": {"erase_at": NOW - timedelta(days=900), "deleted_at": NOW}})
    col("leads").update_one({"message": "新来的"}, {"$set": {"erase_at": NOW + timedelta(days=9000)}})
    assert leads.erase_old() == 1 and leads.erase_old() == 0
    assert sorted(x["message"] for x in col("leads").find({})) == ["", "新来的"]


def test_old_ones_go_even_when_another_reminder_breaks(reader, form, monkeypatch):  # noqa: F811
    from geo.jobs import schedule
    send(reader, form)
    col("leads").update_one({}, {"$set": {"erase_at": NOW - timedelta(days=900)}})
    monkeypatch.setattr(schedule, "REMIND_HOUR", 0)
    monkeypatch.setattr(schedule.hubs, "remind", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        schedule._remind()
    assert col("leads").find_one()["contact"] == ""


def test_only_admin_and_operator(api, reader, form):  # noqa: F811
    send(reader, form)
    api("GET", "/leads", "ed", 403, params=P)
    api("GET", "/leads", "out", 403, params=P)
    api("GET", "/leads/export", "ed", 403, params=P)
    api("DELETE", f"/leads/forms/{form['form_id']}", "out", 403)


@pytest.mark.parametrize("bad, said", [({"title": " "}, "标题"), ({"owner": ""}, "公司名称"), ({"contact": ""}, "联系方式"), ({"public_url": "https://a.example/x"}, "只写到域名"), ({"public_url": "javascript:1"}, "公网地址"), ({"keep_days": 9999}, "保存天数")])
def test_form_needs_what_readers_must_be_told(api, bad, said):  # noqa: F811
    assert said in api("POST", "/leads/forms", "op", 422, json={**P, **FORM, **bad})["detail"]


def test_export_is_plain_text_and_logged(api, reader, form):  # noqa: F811
    send(reader, form, message="=1+1")
    who = {"Authorization": f"Bearer {token('op')}"}
    r = TestClient(app).get("/api/leads/export", params=P, headers=who)
    row = list(openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(min_row=2))[0]
    assert row[4].value == "=1+1" and row[4].data_type == "s"
    assert col("audit_logs").count_documents({"action": "leads_exported"}) == 1


def token(name):
    from geo.auth.sessions import create_session
    return create_session(col("users").find_one({"user_id": name}))


def test_form_can_go_under_our_own_articles(form):
    d = {"draft_id": "d1", "product_id": PID, "title": "水杯怎么选"}
    [x] = links.suggest(d)
    assert x["link_id"] == form["form_id"] and x["url"].endswith(f"k={form['key']}&a=d1")
    [got] = links.chosen(PID, [form["form_id"]], "d1")
    assert got["url"] == x["url"] and links.still_good([got]) == [got]
    col("lead_forms").update_one({}, {"$set": {"on": False}})
    assert links.still_good([got]) == [] and links.suggest(d) == []
    col("lead_forms").update_one({}, {"$set": {"on": True, "public_url": "http://127.0.0.1:18010"}})
    assert links.suggest(d) == [], "读者打不开本机的网址"


def test_english_form(api, reader):  # noqa: F811
    fid = api("POST", "/leads/forms", "op", json={**P, **FORM, "title": "Ask us", "lang": "en"})["form_id"]
    page = reader.get("/api/form", params={"k": col("lead_forms").find_one({"form_id": fid})["key"]}).text
    assert "I agree that" in page and "90 days" in page and "同意" not in page


def test_notice_to_the_group_has_no_personal_words(reader, form, monkeypatch):
    said = []
    monkeypatch.setattr("geo.notify.send", lambda *a: said.append(a))
    send(reader, form)
    assert len(said) == 1 and "王女士" not in str(said) and "138" not in str(said)
