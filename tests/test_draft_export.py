"""稿子导出成 Word 和 Markdown（docs/08 §11）。品牌是虚构的。"""
from __future__ import annotations

import io
import zipfile

import docx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.sessions import create_session
from geo.db import col
from tests.test_pictures import add
from tests.test_publish import FACT, PID, alerts, api, draft  # noqa: F401

TABLE = "| 项目 | 参数 |\n| --- | --- |\n| 容量 | 500 毫升 |"


@pytest.fixture
def get(api):  # noqa: F811
    def ask(kind, user="ed", want=200, did="d1"):
        r = TestClient(app).get(f"/api/content/drafts/{did}/export?format={kind}",
                                headers={"Authorization": f"Bearer {create_session(col('users').find_one({'user_id': user}))}"})
        assert r.status_code == want, r.text
        return r if want == 200 else r.json()["detail"]
    return ask


def word(r):
    d = docx.Document(io.BytesIO(r.content))
    return d, [p.text for p in d.paragraphs if p.text]


def test_word_has_the_words_as_they_are(get):
    draft(prompt_version="qa_v1", body_paragraphs=["云杉水杯容量 500 毫升。\n一天喝四杯就够 <2 升>。", TABLE, "结尾\x0b段。"])
    r = get("docx")
    assert r.headers["content-type"].endswith("wordprocessingml.document") and "filename*=UTF-8''" in r.headers["content-disposition"]
    d, lines = word(r)
    assert lines[0] == "云杉水杯能装多少水" and "第 1 版" in lines[1] and "两项审核都通过" in lines[1]
    assert "能装 500 毫升。" in lines and "云杉水杯容量 500 毫升。\n一天喝四杯就够 <2 升>。" in lines and "本文由 AI 辅助生成，经人工审核。" in lines
    assert [[c.text for c in row.cells] for row in d.tables[0].rows] == [["项目", "参数"], ["容量", "500 毫升"]]
    assert any(FACT["fact"] in x and FACT["source_url"] in x for x in lines)
    assert col("audit_logs").find_one({"action": "draft_exported", "target": "d1"})["detail"] == {"format": "docx", "rev": 1}


def test_unreviewed_draft_says_so_and_a_person_wrote_it(get):
    draft(reviewed=False, prompt_version=None)
    _, lines = word(get("docx"))
    assert "还没审完，不能发布" in lines[1] and not any("AI 辅助" in x for x in lines)


def test_markdown(get):
    draft(prompt_version="qa_v1", body_paragraphs=["第一行\n第二行", TABLE])
    r = get("md")
    text = r.content.decode("utf-8")
    assert r.headers["content-type"].startswith("text/markdown") and text.startswith("# 云杉水杯能装多少水\n\n")
    assert f"第一行  \n第二行\n\n{TABLE}\n\n" in text and "本文由 AI 辅助生成" in text and FACT["source_url"] in text


def test_pictures_go_along(get, api):  # noqa: F811
    a, b = add(api), add(api, "云杉水杯的杯盖")
    draft(images=[{"picture_id": a, "after": 1, "note": "云杉水杯放在桌上"}, {"picture_id": b, "after": 2, "note": "云杉[水杯]的杯盖"}])
    d, lines = word(get("docx"))
    assert len(d.inline_shapes) == 2 and lines.index("云杉水杯放在桌上") == lines.index("云杉水杯容量 500 毫升。") + 1
    r = get("md")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert r.headers["content-type"] == "application/zip" and sorted(z.namelist()) == ["稿子.md", "配图1.jpeg", "配图2.jpeg"]
    text = z.read("稿子.md").decode()
    assert "云杉水杯容量 500 毫升。\n\n![云杉水杯放在桌上](配图1.jpeg)\n\n" in text and r"![云杉\[水杯\]的杯盖](配图2.jpeg)" in text


def test_picture_deleted_from_the_library_is_not_sent_out(get, api):  # noqa: F811
    a = add(api)
    draft(images=[{"picture_id": a, "after": 1, "note": "云杉水杯放在桌上"}])
    api("DELETE", f"/pictures/{a}", "ed")
    assert "云杉水杯放在桌上" in get("docx", want=409)


def test_hub_lists_its_articles(get):
    draft(kind="hub", items=[{"record_id": "r", "url": "https://yunshan.example/1", "title": "怎么洗", "summary": "用温水。"}])
    assert "[怎么洗](https://yunshan.example/1)" in get("md").content.decode() and {"怎么洗", "用温水。", "https://yunshan.example/1"} <= set(word(get("docx"))[1])


def test_who_and_when(get):
    draft()
    get("docx", "out", 403)
    get("docx", "cl", 403)
    get("pdf", want=422)
    draft("d2", status="failed")
    assert "没写成" in get("docx", want=409, did="d2")


def test_sources_from_files_show_only_the_file_name(get):
    col("brand_facts").update_one({"fact_id": "f1"}, {"$set": {"source_url": "doc://内部#资料.pdf#p3"}})
    draft()
    text = get("md").content.decode()
    assert "（内部#资料.pdf）" in text and "doc://" not in text
