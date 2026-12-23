"""备稿：系统排好标题和正文，由人复制到平台发，发完回来填网址。

字数只写查到出处的（docs/29 第 8 节），超过了只提醒。没查到的不写数字。
"""
from __future__ import annotations

from .base import Platform

PLATFORMS = [
    Platform("zhihu", "知乎"),
    Platform("sohu", "搜狐号"),
    Platform("wangyi", "网易号", title_max=30, limit_note="2017 年的规范，可能过时"),
    Platform("toutiao", "头条号"),
    Platform("xiaohongshu", "小红书", title_max=20, body_max=1000, limit_note="按普通图文笔记算"),
    Platform("douyin", "抖音", body_max=8000, limit_note="按长图文算，来自媒体报道"),
    Platform("smzdm", "什么值得买"),
]
