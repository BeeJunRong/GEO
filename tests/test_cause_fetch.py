"""抓网页：只连公网，跳转也查，限制大小和时间；正文提取。"""
from __future__ import annotations

import gzip
import socket
import threading
import time
import tracemalloc

import httpx
import pytest

from geo.diagnosis import fetch
from geo.diagnosis.fetch import fetch_page, is_public
from geo.diagnosis.page import parse_page

PUBLIC = "93.184.216.34"
DNS = {"shop.example": [PUBLIC], "www.shop.example": ["93.184.216.35"], "inner.example": ["10.0.0.8"],
       "mixed.example": [PUBLIC, "127.0.0.1"], "v6.example": ["::ffff:169.254.169.254"]}


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    def lookup(host, port, *_, **__):
        try:
            ips = [str(fetch.ipaddress.ip_address(host.strip("[]")))]
        except ValueError:
            ips = DNS.get(host) or []
        if not ips:
            raise socket.gaierror("no such host")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port)) for ip in ips]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", lookup)


def _site(handler):
    seen = []

    def wrap(req):
        seen.append(req)
        return handler(req)
    return httpx.MockTransport(wrap), seen


OK = lambda r: httpx.Response(200, html="<p>正文</p>")  # noqa: E731


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0",
                                "100.64.0.1", "198.18.0.1", "224.0.0.1", "::1", "fe80::1", "fe80::1%eth0", "fd00::1",
                                "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "ff02::1"])
def test_private_addresses(ip):
    assert not is_public(ip)


def test_public_addresses():
    assert is_public(PUBLIC) and is_public("2606:2800:220:1:248:1893:25c8:1946")


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://[::1]/", "http://inner.example/", "https://mixed.example/", "http://v6.example/",
    "file:///etc/passwd", "ftp://shop.example/", "http://shop.example:27017/", "http://a@shop.example/", "不是网址", "http://"])
def test_refused_without_any_request(url):
    transport, seen = _site(OK)
    p = fetch_page(url, transport=transport)
    assert p.error and p.status is None and not seen


def test_connects_to_the_checked_address():
    """查过的地址和实际连的地址是同一个，换解析结果也绕不过去。"""
    transport, seen = _site(OK)
    p = fetch_page("https://shop.example/a?b=1", transport=transport)
    assert (p.status, p.error, p.html) == (200, "", b"<p>\xe6\xad\xa3\xe6\x96\x87</p>")
    assert (seen[0].url.host, seen[0].url.raw_path) == (PUBLIC, b"/a?b=1")
    assert seen[0].headers["host"] == "shop.example"
    assert seen[0].extensions["sni_hostname"] == "shop.example"


def test_chinese_domain():
    DNS["xn--fsqu00a.example"] = [PUBLIC]
    transport, seen = _site(OK)
    assert fetch_page("http://例子.example/路径", transport=transport).status == 200
    assert seen[0].headers["host"] == "xn--fsqu00a.example"


def test_redirect_is_followed_and_checked_again():
    transport, seen = _site(lambda r: OK(r) if r.url.path == "/new" else httpx.Response(302, headers={"location": "https://www.shop.example/new"}))
    p = fetch_page("http://shop.example/", transport=transport)
    assert p.status == 200 and p.url == "https://www.shop.example/new"
    for target in ("http://169.254.169.254/latest", "http://inner.example/", "//127.0.0.1/", "file:///etc/passwd"):
        transport, seen = _site(lambda r, t=target: httpx.Response(302, headers={"location": t}))
        p = fetch_page("http://shop.example/", transport=transport)
        assert p.error and p.status is None and len(seen) == 1


def test_redirect_loop_stops():
    transport, seen = _site(lambda r: httpx.Response(302, headers={"location": "/again"}))
    assert "跳转" in fetch_page("http://shop.example/", transport=transport).error
    assert len(seen) == fetch.MAX_REDIRECTS + 1


def test_status_size_type_and_network_errors():
    def page(handler):
        return fetch_page("http://shop.example/", transport=_site(handler)[0])

    assert (page(lambda r: httpx.Response(403)).status, page(lambda r: httpx.Response(403)).error) == (403, "")
    big = page(lambda r: httpx.Response(200, headers={"content-type": "text/html"}, content=b"a" * (fetch.MAX_BYTES + 5)))
    assert len(big.html) == fetch.MAX_BYTES
    assert "不是网页" in page(lambda r: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")).error

    def timeout(r):
        raise httpx.ReadTimeout("slow")
    assert page(timeout).error and page(timeout).status is None


@pytest.mark.parametrize("start", [
    b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n",                                    # 正文一个字一个字给
    b"HTTP/1.1 200 OK\r\nX-A: ",                                                             # 响应头永远不结束
    b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n5;",  # 分块长度那一行永远不结束
])
def test_slow_site_is_cut_off(monkeypatch, start):
    """真的开一个慢网站：每次都在超时之前给一个字，只能靠总时间拦住。"""
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(10)
    stopped = threading.Event()

    def drip():
        conn, _ = server.accept()
        with conn:
            conn.recv(4096)
            try:
                conn.sendall(start)
                for _ in range(200):
                    conn.sendall(b"a")
                    time.sleep(0.05)
            except OSError:
                stopped.set()

    threading.Thread(target=drip, daemon=True).start()
    target = httpx.URL(f"http://127.0.0.1:{server.getsockname()[1]}/")
    monkeypatch.setattr(fetch, "_checked", lambda url: (target, httpx.URL(url)))
    monkeypatch.setattr(fetch, "MAX_SECONDS", 0.5)
    begin = time.monotonic()
    p = fetch_page("http://shop.example/")
    assert "太慢" in p.error and p.status is None and time.monotonic() - begin < 3
    assert stopped.wait(5)  # 到点真的断开，不在后台一直连着
    server.close()


# ---- 正文提取 ----
HTML = """<!doctype html><html><head><title>甲精华 介绍</title><meta name="description" content="甲精华的容量和价格">
<script>var x = "脚本里的字"</script></head><body>
<header><a href="/">首页</a></header><nav><ul><li><a>产品</a></li><li><a>门店</a></li></ul></nav>
<main><header><h1>甲精华</h1></header><p>容量 <b>30ml</b>，售价 <a href="/p">299 元</a>。</p>
<div>第二段<br>第三段</div><div style="display:none">藏起来的字</div>
<ul><li><a href="/1">相关文章一</a></li></ul></main>
<footer>版权所有</footer><noscript>请开启脚本</noscript></body></html>"""


def test_parse_page_keeps_body_only():
    p = parse_page(HTML.encode())
    assert (p.title, p.summary) == ("甲精华 介绍", "甲精华的容量和价格")
    assert p.paragraphs == ["甲精华", "容量 30ml，售价 299 元。", "第二段", "第三段"]
    assert p.nav_chars == len("首页产品门店相关文章一版权所有") and p.has_script


@pytest.mark.parametrize("html,declared", [
    ("<p>中文正文</p>".encode(), None),
    ("<meta charset='gb2312'><p>中文正文</p>".encode("gbk"), None),
    ("<p>中文正文</p>".encode("gbk"), "GBK"),
    ("<?xml version='1.0' encoding='utf-8'?><html><body><p>中文正文</p></body></html>".encode(), "bad-name"),
])
def test_parse_page_encodings(html, declared):
    assert parse_page(html, declared).paragraphs == ["中文正文"]


@pytest.mark.parametrize("html", [
    "<table><tr><th>容量</th><td>30ml</td></tr><tr><th>售价</th><td>299 元</td></tr></table>",
    "<dl><dt>容量</dt><dd>30ml</dd><dt>售价</dt><dd>299 元</dd></dl>",
])
def test_parameter_table_keeps_name_and_value_together(html):
    """参数表一行算一段：拆开的话，「售价 299 元」这句原文就对不上了。"""
    assert parse_page(html.encode()).paragraphs == ["容量 30ml", "售价 299 元"]


@pytest.mark.parametrize("style", ["font-size:1.2em", "font-size:1rem", "color:#fff"])
def test_visible_text_is_kept(style):
    """深色横幅上的白字，底色常写在别处，不能当成看不见。"""
    html = f"<div class='dark'><p style='{style}'>售价 299 元</p></div>"
    assert parse_page(html.encode()).paragraphs == ["售价 299 元"]


def test_parse_page_without_body_tag():
    """源码没写 <body> 时，解析库会把 <nav> 这类标签放进 <head>，里面的字不能丢。"""
    p = parse_page("<title>标题</title><nav><a>产品</a></nav><article>正文第一段</article><p>第二段</p>".encode())
    assert p.paragraphs == ["正文第一段", "第二段"] and p.nav_chars == 2


def test_parse_page_survives_junk():
    for junk in (b"", b"   ", b"\x00\x01", b"<div>" * 5000 + b"x"):
        assert isinstance(parse_page(junk).paragraphs, list)


# ---- 压缩和编码 ----
def _packed(body, how="gzip"):
    return lambda r: httpx.Response(200, headers={"content-type": "text/html", "content-encoding": how}, content=iter([body]))


def test_packed_page_is_read_but_a_bomb_stops_at_the_limit():
    page = "<p>正文</p>".encode()
    assert fetch_page("https://shop.example/", _site(_packed(gzip.compress(page)))[0]).html == page
    bomb = gzip.compress(b"a" * 50_000_000)
    tracemalloc.start()
    p = fetch_page("https://shop.example/", _site(_packed(bomb))[0])
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(p.html) == fetch.MAX_BYTES and peak < 10_000_000


@pytest.mark.parametrize("how, body", [("gzip, gzip", gzip.compress(gzip.compress(b"x"))), ("br", b"x"), ("gzip", b"not gzip")])
def test_other_packing_is_refused(how, body):
    p = fetch_page("https://shop.example/", _site(_packed(body, how))[0])
    assert "压缩" in p.error and not p.html


def test_odd_charset_is_not_used():
    page = "<p>正文正文</p>"
    assert parse_page(page.encode(), "punycode").paragraphs == parse_page(page.encode(), "utf-8").paragraphs
    assert parse_page(page.encode("gbk"), "gb2312").paragraphs == ["正文正文"]
