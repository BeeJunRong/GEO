"""公众号的留言接口：查自己发过的文章、读留言、回复一条留言。字段和错误码见 docs/30 §9，还没有在真平台上测过。

精选、删除、开关留言的接口不接。
"""
from __future__ import annotations

from typing import Any, Iterator

from ..publish.platforms import weixin as base
from ..publish.platforms.base import AccountTrouble, Unclear, post, raise_for

_STOP = {**base._STOP, 88000: "账号没有留言权限"}
_REFUSE = (88001, 88007, 88008, 88010, 61500, 61501)
ALREADY = 88005
PAGE = 49        # 文档说 50 条及以上会被拒绝
MAX_PAGES = 40   # 一篇最多读这么多页，防止平台给的总数不对时停不下来

get_token = base.get_token


class AlreadyReplied(Exception):
    """平台说这条留言已经回复过。"""


def _call(path: str, body: dict[str, Any], token: str) -> dict[str, Any]:
    r = post(f"{base.HOST}{path}", body, params={"access_token": token})
    code = r.get("errcode", 0)
    if code == ALREADY:
        raise AlreadyReplied
    if code:
        raise_for(code, r.get("errmsg"), _STOP, _REFUSE)
    return r


def articles(day: str, token: str) -> list[dict[str, Any]]:
    """这个账号在某一天发的文章。只查得到自己的。"""
    rows = _call("/datacube/getarticletotaldetail", {"begin_date": day, "end_date": day}, token).get("list")
    if not isinstance(rows, list):
        raise Unclear("平台的回答里没有文章列表")
    out = []
    for a in rows:
        msg, _, nth = str(a.get("msgid") or "").partition("_")
        if msg.isdigit() and nth.isdigit() and int(nth) >= 1:  # msgid 里第几篇从 1 数，留言接口从 0 数
            out.append({"ref": {"msg_data_id": int(msg), "index": int(nth) - 1}, "title": str(a.get("title") or ""), "url": str(a.get("content_url") or "")})
    return out


def comments(ref: dict[str, int], token: str) -> Iterator[dict[str, Any]]:
    """一篇文章下的全部留言。"""
    for page in range(MAX_PAGES):
        r = _call("/cgi-bin/comment/list", {**ref, "begin": page * PAGE, "count": PAGE, "type": 0}, token)
        rows, total = r.get("comment") or [], r.get("total")
        if not isinstance(rows, list) or type(total) is not int:
            raise Unclear("平台的回答里没有留言列表")
        yield from (c for c in rows if type(c.get("user_comment_id")) is int and isinstance(c.get("content"), str))
        if not rows or (page + 1) * PAGE >= total:
            return


def reply(ref: dict[str, int], user_comment_id: int, text: str, token: str) -> str:
    """回复一条。返回平台说了什么。"""
    r = _call("/cgi-bin/comment/reply/add", {**ref, "user_comment_id": user_comment_id, "content": text}, token)
    if r.get("errcode") != 0:
        raise Unclear("平台的回答里没有错误码")
    return f"错误码 0：{r.get('errmsg') or ''}"


__all__ = ["AccountTrouble", "AlreadyReplied", "articles", "comments", "get_token", "reply"]
