"""官网发布带封面、分类、标签（docs/29 §11）。网站是本机的假服务器，品牌、账号、密钥都是虚构的，没有在真网站上测过。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from geo.db import col
from geo.publish.platforms import website
from tests.test_publish import INFO, account, alerts, api, draft, keys, run, skip_gap, task  # noqa: F401
from tests.test_publish_site import LINK, ME, POSTS, due, posts, site, site_account  # noqa: F401

WP = "/wp-json/wp/v2/"
MEDIA, CATS, TAGS = WP + "media", WP + "categories", WP + "tags"
FULL = {**INFO, "categories": ["水杯 & 茶具"], "tags": ["保温杯"]}


@pytest.fixture()
def wp(site, monkeypatch):  # noqa: F811
    """假的 WordPress：有一个分类，没有标签；封面图取得到。"""
    monkeypatch.setattr(website, "fetch_image", lambda url: SimpleNamespace(error="", html=b"fake-jpg", kind="image/jpeg"))
    site.replies |= {("GET", MEDIA): (200, []), ("POST", MEDIA): (201, {"id": 9}),
                     ("GET", CATS): (200, [{"id": 4, "name": "别的水杯"}, {"id": 5, "name": "水杯 &amp; 茶具"}]),
                     ("GET", TAGS): (200, []), ("POST", TAGS): (201, {"id": 31, "name": "保温杯"})}
    return site


def send(api, keys, kind="wordpress", want=200, **info):  # noqa: F811
    """审过的稿、填好封面分类标签，点了发布。返回任务编号。"""
    draft()
    aid = site_account(api, keys, kind)
    api("PUT", "/publish/drafts/d1/info", "ed", want, json={**FULL, **info})
    return want == 200 and api("POST", "/publish/tasks", "ed", json={"draft_id": "d1", "rev": 1, "account_id": aid})["task_id"]


def made(srv, path):
    return [r for r in posts(srv) if r.path == path]


# ---- WordPress ----

def test_article_goes_out_with_cover_category_and_tag(api, keys, wp):  # noqa: F811
    tid = send(api, keys)
    run()
    assert task(tid)["status"] == "published"
    (up,), (tag,), (post,) = made(wp, MEDIA), made(wp, TAGS), made(wp, POSTS)
    assert up.body == b"fake-jpg" and up.headers["Content-Type"] == "image/jpeg"
    assert up.headers["Content-Disposition"].startswith('attachment; filename="geo-d1-v1-cover-') and up.headers["Content-Disposition"].endswith('.jpeg"')
    assert json.loads(tag.body) == {"name": "保温杯"}
    got = json.loads(post.body)
    assert (got["featured_media"], got["categories"], got["tags"]) == (9, [5], [31])
    assert col("publish_records").find_one({"task_id": tid})["info"]["categories"] == ["水杯 & 茶具"]


def test_nothing_extra_is_asked_when_nothing_is_chosen(api, keys, wp):  # noqa: F811
    send(api, keys, cover_url="", categories=[], tags=[])
    run()
    assert {r.path for r in wp.received} == {POSTS} and not {"featured_media", "categories", "tags"} & set(json.loads(posts(wp)[0].body))


def test_retry_uses_the_picture_uploaded_before(api, keys, wp):  # noqa: F811
    wp.replies[("POST", POSTS)] = (503, b"")
    tid = send(api, keys)
    run()
    name = made(wp, MEDIA)[0].headers["Content-Disposition"].split('"')[1].removesuffix(".jpeg")
    wp.replies |= {("GET", MEDIA): (200, [{"id": 9, "slug": name}]), ("GET", TAGS): (200, [{"id": 31, "name": "保温杯"}]),
                   ("POST", POSTS): (201, {"id": 77, "link": LINK, "status": "publish"})}
    due()
    run()
    assert task(tid)["status"] == "published" and len(made(wp, MEDIA)) == 1 and len(made(wp, TAGS)) == 1
    assert json.loads(made(wp, POSTS)[-1].body)["featured_media"] == 9


def test_article_already_there_uploads_nothing(api, keys, wp):  # noqa: F811
    wp.replies[("GET", POSTS)] = (200, [{"id": 70, "slug": "geo-d1-v1", "link": LINK, "status": "publish"}])
    tid = send(api, keys)
    run()
    assert task(tid)["status"] == "published" and not posts(wp)


def test_missing_category_is_told_and_can_be_fixed(api, keys, wp):  # noqa: F811
    """分类是客户网站的栏目，不替人新建。"""
    tid = send(api, keys, categories=["新闻"])
    run()
    t = task(tid)
    assert t["status"] == "failed" and "没有「新闻」这个分类" in t["reason"] and "水杯 & 茶具" in t["reason"] and not posts(wp)
    assert col("channel_accounts").find_one({})["enabled"], "分类填错不关账号的事"
    api("PUT", "/publish/drafts/d1/info", "ed", json=FULL)
    api("POST", f"/publish/tasks/{tid}/result", "ed", json={"result": "not_sent"})
    skip_gap()
    run()
    assert task(tid)["status"] == "published"


def test_no_right_to_upload_does_not_stop_the_account(api, keys, wp):  # noqa: F811
    wp.replies[("POST", MEDIA)] = (403, {"code": "rest_cannot_create"})
    tid = send(api, keys)
    run()
    assert task(tid)["status"] == "failed" and "上传图片" in task(tid)["reason"]
    assert col("channel_accounts").find_one({})["enabled"] and not made(wp, POSTS)


def test_unreachable_cover_is_not_skipped_silently(api, keys, wp, monkeypatch):  # noqa: F811
    monkeypatch.setattr(website, "fetch_image", lambda url: SimpleNamespace(error="图片太大", html=b"", kind=""))
    tid = send(api, keys)
    run()
    assert task(tid)["status"] == "failed" and "封面图取不到：图片太大" in task(tid)["reason"] and not posts(wp)


def test_connection_check_tells_when_pictures_cannot_be_uploaded(api, keys, wp):  # noqa: F811
    wp.replies[("GET", ME)] = (200, {"id": 3, "capabilities": {"publish_posts": True}})
    aid = site_account(api, keys)
    assert "带封面图或配图的发不出去" in api("POST", f"/publish/accounts/{aid}/check", "op")["message"]


# ---- 接收接口 ----

def test_receiver_gets_cover_categories_and_tags_as_data(api, keys, site):  # noqa: F811
    send(api, keys, "webhook")
    run()
    article = json.loads(site.received[0].body)["article"]
    assert (article["cover_url"], article["categories"], article["tags"]) == (INFO["cover_url"], ["水杯 & 茶具"], ["保温杯"])


def test_choice_saved_before_this_version_still_goes_out(api, keys, site):  # noqa: F811
    tid = send(api, keys, "webhook")
    col("publish_tasks").update_one({"task_id": tid}, {"$unset": {"info.categories": "", "info.tags": ""}})
    run()
    article = json.loads(site.received[0].body)["article"]
    assert task(tid)["status"] == "published" and article["categories"] == [] and article["tags"] == []


# ---- 填的时候 ----

def test_names_are_cleaned(api, keys):  # noqa: F811
    send(api, keys, categories=[" 新闻 ", "新闻", ""], tags=["保温", "保温 "])
    info = col("content_drafts").find_one({})["publish_info"]
    assert info["categories"] == ["新闻"] and info["tags"] == ["保温"]


@pytest.mark.parametrize("bad", [{"categories": list("一二三四五六")}, {"tags": [str(n) for n in range(11)]}, {"tags": ["长" * 31]}])
def test_too_many_or_too_long_is_refused(api, keys, bad):  # noqa: F811
    send(api, keys, want=422, **bad)
