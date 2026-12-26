"""公众号：只写进草稿箱，由人到公众平台点发布。发布和群发的接口不能接（docs/29 第 2 节）。留言接口在 replies/weixin.py。

几步：取凭据、上传封面和正文里的配图、新增草稿。凭据每次现取，不保存。还没有在真平台上测过。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...diagnosis.fetch import fetch_image
from .base import Platform, Refused, Sent, Unclear, body_html, paragraphs, picture_file, post, raise_for, to_html

HOST = "https://api.weixin.qq.com"
_KEY, _LIMIT, _BANNED = "密钥不对，或者换过", "调用次数超了", "接口没有权限，或者账号受限"
_STOP = {40001: _KEY, 40013: _KEY, 40014: _KEY, 40125: _KEY, 41002: _KEY, 41004: _KEY, 42001: _KEY,
         40164: "服务器的 IP 不在公众平台的白名单里", 45009: _LIMIT, 45011: _LIMIT, 48001: _BANNED, 48004: _BANNED, 50002: _BANNED,
         89503: "要管理员在公众平台确认", 89506: "管理员没有同意这个 IP 调用", 89507: "管理员没有同意这个 IP 调用"}
_REFUSE = (40002, 40007, 43002, 45002, 45003, 45004, 45110, 47001, 53404, 53405, 53406)
DIGEST_MAX = 120
PICTURE_LEN = 500  # 一张配图的网址和说明大约占多少字


def _ask(path: str, want: str, body: Any = None, **kw: Any) -> str:
    """调一步，返回要用的那一项。"""
    r = post(f"{HOST}{path}", body, **kw)
    if r.get("errcode"):
        raise_for(r["errcode"], r.get("errmsg"), _STOP, _REFUSE)
    if not isinstance(r.get(want), str) or not r[want]:
        raise Unclear("平台的回答里缺东西")
    return r[want]


def get_token(keys: dict[str, str]) -> str:
    """现取凭据，也放进 keys，报错时才能一起遮住。"""
    keys["access_token"] = _ask("/cgi-bin/stable_token", "access_token",
                                {"grant_type": "client_credential", "appid": keys["appid"], "secret": keys["secret"]})
    return keys["access_token"]


@dataclass
class Weixin(Platform):
    def problem(self, content: dict[str, Any], info: dict[str, Any]) -> str:
        if (n := len(content["title"])) > self.title_max:
            return f"标题 {n} 字，公众号最多 {self.title_max} 字"
        if len(to_html(paragraphs(content, info))) + PICTURE_LEN * len(content.get("images") or []) >= self.body_max:
            return f"正文太长，公众号要少于 {self.body_max} 字"
        return ""

    def missing(self, info: dict[str, Any]) -> str:
        return "" if info["cover_url"] else "没有封面图，写不进公众号的草稿箱。补上封面图网址以后会接着写"

    def send(self, content: dict[str, Any], info: dict[str, Any], account: dict[str, Any], keys: dict[str, str],
             task: dict[str, Any]) -> Sent:
        token = get_token(keys)
        cover = fetch_image(info["cover_url"])
        if cover.error:
            raise Refused(f"封面图取不到：{cover.error}")
        auth = {"access_token": token}
        name = f"cover.{cover.kind.split('/')[1]}"
        media = _ask("/cgi-bin/material/add_material", "media_id", params={**auth, "type": "image"},
                     files={"media": (name, cover.html, cover.kind)})

        def upload(picture_id: str) -> str:
            data, kind = picture_file(picture_id)
            return _ask("/cgi-bin/media/uploadimg", "url", params=auth, files={"media": (f"picture.{kind.split('/')[1]}", data, kind)})
        article = {"article_type": "news", "title": content["title"], "content": body_html(content, info, upload), "thumb_media_id": media}
        if 0 < len(content["summary"]) <= DIGEST_MAX:  # 太长就不填，不替人截短
            article["digest"] = content["summary"]
        return Sent("draft_box", _ask("/cgi-bin/draft/add", "media_id", {"articles": [article]}, params=auth))


PLATFORMS = [Weixin("weixin", "公众号", way="draft_box", key_fields=("appid", "secret"), title_max=32, body_max=20000, reply_api=True, pictures=True,
                    draft_todo="到公众平台的草稿箱检查一遍，声明用了 AI，点发布，再回来填网址")]
