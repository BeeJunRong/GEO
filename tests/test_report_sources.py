"""来源网站和常驻来源：同一个问题多次问，八成以上回答都引用的网站。"""
from __future__ import annotations

import pytest

from geo.report.sources import count_sites, has_source_info, resident_sites, site


def _row(qid, *hosts, status=None):
    snap = {"question_id": qid, "cited_urls": [f"https://{h}/a" for h in hosts]}
    if status:
        snap["cited_urls_status"] = status
    return {"question": {"text": f"问题{qid}"}, "snapshot": snap, "score": None}


@pytest.mark.parametrize("url,want", [
    ("https://www.a.example/x?y=1", "a.example"), ("http://B.example:80/", "b.example"),
    ("https://www.doubao.com/chat/1", None), ("不是网址", None), ("http://[坏的", None)])
def test_site(url, want):
    assert site(url) == want


def test_resident_needs_four_of_five():
    rows = [_row("q1", "a.example", "b.example")] * 3 + [_row("q1", "a.example"), _row("q1", "c.example")]
    assert resident_sites(rows) == [
        {"question_id": "q1", "question": "问题q1", "asked": 5, "judged": True, "sites": [("a.example", 4)]}]


@pytest.mark.parametrize("asked,need", [(3, 3), (4, 4), (5, 4), (6, 5), (10, 8)])
def test_threshold_is_eighty_percent_rounded_up(asked, need):
    def sites(times):
        rows = [_row("q", "a.example")] * times + [_row("q", status="ok")] * (asked - times)
        return resident_sites(rows)[0]["sites"]
    assert sites(need) == [("a.example", need)] and sites(need - 1) == []


def test_fewer_than_three_answers_is_not_judged():
    got = resident_sites([_row("q1", "a.example")] * 2)[0]
    assert (got["judged"], got["sites"]) == (False, [])


def test_same_site_twice_in_one_answer_counts_once():
    row = _row("q1", "a.example", "www.a.example")
    assert resident_sites([row] * 3)[0]["sites"] == [("a.example", 3)]
    assert count_sites([row])[0]["a.example"] == 1


def test_answers_without_source_info_are_left_out():
    """通道没给来源的回答不能当成「没有引用」，不然会把常驻来源漏判。"""
    rows = [_row("q1", "a.example")] * 3 + [_row("q1", status="unavailable")] * 2
    assert resident_sites(rows)[0]["asked"] == 3
    assert resident_sites(rows)[0]["sites"] == [("a.example", 3)]
    assert resident_sites([_row("q1", status="unavailable")] * 5) == []


def test_old_answers_with_no_status_and_no_links_are_unknown():
    """早期的网页快照没记来源状态：一个来源链接都没有时，分不清是没引用还是没抓到。平台自己的链接不当来源。"""
    known = [_row("q1", "a.example"), _row("q1", status="ok"), _row("q1", "a.example", status="ok")]
    unknown = [_row("q1"), _row("q1", "www.doubao.com"), _row("q1", status="unavailable")]
    assert [has_source_info(r) for r in known + unknown] == [True] * 3 + [False] * 3
    assert resident_sites(known + unknown)[0]["asked"] == 3


def test_count_sites():
    count, with_links = count_sites([_row("q1", "a.example"), _row("q1"), _row("q2", "a.example", "b.example")])
    assert dict(count) == {"a.example": 2, "b.example": 1} and with_links == 2
