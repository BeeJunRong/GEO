"""不用登录就能打开的分享链接。只有这一个接口不要求登录，能看到的只有审核通过的那一份报告。docs/31 §4.2。"""
from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from geo.report import shares

router = APIRouter(tags=["share"])

GONE = ("<!DOCTYPE html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>链接打不开了</title><body style='font-family:sans-serif;text-align:center;padding:80px 20px;color:#333'>"
        "<h1 style='font-size:22px'>链接打不开了</h1><p>可能过期了，或者已经收回。请向给你链接的人再要一个。</p>")
HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'"}


@router.get("/share")
def get_share(t: str = Query("", max_length=100)) -> HTMLResponse:
    """随机字符放在参数里：nginx 的日志不记参数，放在路径里就会记下来。"""
    page = shares.open_page(t) if t else None
    return HTMLResponse(page or GONE, status_code=200 if page else 404, headers=HEADERS)
