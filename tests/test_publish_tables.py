"""稿子里的表格发出去是真的表格（docs/29 §16）。网站和公众号都是本机假的。"""
from __future__ import annotations

import json

from geo.publish.platforms.base import table_rows, to_html
from tests.test_publish import INFO, account, alerts, api, draft, keys, run, skip_gap, task  # noqa: F401
from tests.test_publish_site import POSTS, posts, site, site_account  # noqa: F401

TABLE = "| 项目 | 参数 |\n| --- | --- |\n| 容量 | 50ml |\n| 材质 | 316 & <钢> |"


def test_table_paragraph_becomes_a_table():
    out = to_html([TABLE])
    assert out.count("<tr>") == 3 and out.count("<th ") == 2 and out.count("<td ") == 4
    assert "|" not in out and "---" not in out
    assert "316 &amp; &lt;钢&gt;" in out


def test_short_and_long_rows_are_kept_whole():
    out = to_html(["| 甲 | 乙 |\n| --- | --- |\n| 只有一格 |\n| 一 | 二 | 三 |"])
    assert out.count("<tr>") == 3 and out.count("<th ") == 3 and out.count("<td ") == 6 and "三" in out


def test_escaped_bar_stays_inside_its_cell():
    assert table_rows("| 型号 | 价格 |\n| --- | --- |\n| A\\|B | 99 元 |")[1] == ["A|B", "99 元"]


def test_empty_cell_is_not_lost():
    assert table_rows("| 项目 | 我们 |\n| --- | --- |\n| 容量 |  |")[1] == ["容量", ""]


def test_plain_text_with_bars_is_not_a_table():
    for text in ("甲 | 乙", "| 只有一行 |", "第一行\n| 甲 | 乙 |", "| --- | --- |\n| --- | --- |"):
        assert table_rows(text) is None and "<table" not in to_html([text])


def test_line_breaks_inside_a_paragraph_are_kept():
    assert to_html(["画面：杯子\n文案：能装 50ml"]) == "<p>画面：杯子<br>文案：能装 50ml</p>"


def test_wordpress_gets_a_real_table(api, keys, site):  # noqa: F811
    d = draft(body_paragraphs=["先看两项。", TABLE])
    aid = site_account(api, keys)
    api("PUT", f"/publish/drafts/{d}/info", "ed", json=INFO | {"cover_url": ""})
    api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})
    run()
    got = json.loads([r for r in posts(site) if r.path == POSTS][0].body)["content"]
    assert "<table" in got and "50ml</td>" in got and "| 容量" not in got
