"""备稿：系统排好标题和正文，由人复制到平台发，发完回来填网址。

字数只写查到出处的（docs/29 第 8 节），超过了只提醒。没查到的不写数字。
"""
from __future__ import annotations

from .base import Platform

PLATFORMS = [
    Platform("zhihu", "知乎", editor_url="https://zhuanlan.zhihu.com/write", hosts=("zhihu.com",)),
    Platform("sohu", "搜狐号", editor_url="https://mp.sohu.com/", hosts=("sohu.com",)),
    Platform("wangyi", "网易号", title_max=30, limit_note="2017 年的规范，可能过时",
             editor_url="https://mp.163.com/", hosts=("163.com",)),
    Platform("toutiao", "头条号", editor_url="https://mp.toutiao.com/profile_v4/graphic/publish", hosts=("toutiao.com",)),
    Platform("xiaohongshu", "小红书", title_max=20, body_max=1000, limit_note="按普通图文笔记算",
             editor_url="https://creator.xiaohongshu.com/publish/publish", hosts=("xiaohongshu.com",)),
    Platform("douyin", "抖音", body_max=8000, limit_note="按长图文算，来自媒体报道",
             editor_url="https://creator.douyin.com/", hosts=("douyin.com",)),
    Platform("smzdm", "什么值得买", editor_url="https://post.smzdm.com/", hosts=("smzdm.com",)),
]
