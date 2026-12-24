"""抓客户页面和被引用的页面，给查原因用（docs/07 §8）；也用来取公众号草稿的封面图（docs/29 §7）。

地址来自人工填写和大模型回答里的链接，都不可信：只连公网地址，每次跳转重新查，
并且直接连查过的那个地址，防止查完以后域名换了解析结果。
"""
from __future__ import annotations

import ipaddress
import socket
import threading
import zlib
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

MAX_BYTES = 2_000_000
MAX_SECONDS = 15.0
MAX_REDIRECTS = 5
_STEP_SECONDS = 5.0
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PageCheck/1.0)", "Accept": "text/html",
            "Accept-Encoding": "identity"}
_IMAGES = ("image/jpeg", "image/png", "image/gif", "image/bmp")
_PUBLIC_V6 = ipaddress.ip_network("2000::/3")


class _Stop(Exception):
    """不能继续抓，信息直接给人看。"""


@dataclass
class Page:
    """error 为空表示网站有回应，status 是它的状态码；error 不为空表示我们没拿到页面。"""
    url: str
    status: int | None = None
    html: bytes = b""
    encoding: str | None = None
    error: str = ""
    kind: str = ""


def is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    # 包着 IPv4 的写法（::ffff:、64:ff9b::、2002::、Teredo）可能指向内网，一律不连
    if a.version == 6 and (a not in _PUBLIC_V6 or a.sixtofour or a.teredo):
        return False
    return a.is_global and not a.is_multicast


def _checked(url: str) -> tuple[httpx.URL, httpx.URL]:
    """检查地址，返回 (换成 IP 的地址, 原地址)。"""
    u = httpx.URL(url)
    if u.scheme not in ("http", "https") or not u.host or u.userinfo:
        raise _Stop("网址不对，要以 http:// 或 https:// 开头")
    host, port = u.raw_host.decode("ascii"), u.port or (443 if u.scheme == "https" else 80)
    if port not in (80, 443):  # 其他端口多半是后台服务
        raise _Stop("只能访问普通网站端口（80、443）")
    ips = sorted((i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)), key=lambda i: ":" in i)
    if not ips or not all(is_public(i) for i in ips):
        raise _Stop("这个网址指向内部网络，不允许访问")
    return u.copy_with(host=ips[0]), u


def _read(r: httpx.Response) -> bytes:
    """最多要 MAX_BYTES。压缩过的自己解，解到这么多就停：几百字节能解出几百兆。"""
    packed = r.headers.get("content-encoding", "").strip().lower()
    if packed not in ("", "identity", "gzip"):
        raise _Stop("网站用了读不了的压缩方式")
    buf = bytearray()
    for chunk in r.iter_raw() if packed == "gzip" else r.iter_bytes():
        buf += chunk
        if len(buf) >= MAX_BYTES:
            break
    if packed != "gzip":
        return bytes(buf[:MAX_BYTES])
    try:
        return zlib.decompressobj(31).decompress(bytes(buf), MAX_BYTES)
    except zlib.error:
        raise _Stop("网页的压缩内容是坏的") from None


def _fetch(client: httpx.Client, url: str, images: bool, also: tuple[str, ...] = ()) -> Page:
    try:
        for _ in range(MAX_REDIRECTS + 1):
            target, origin = _checked(url)
            req = client.build_request("GET", target, headers={"Host": origin.netloc.decode("ascii")},
                                       extensions={"sni_hostname": origin.raw_host.decode("ascii")})
            r = client.send(req, stream=True)
            try:
                if r.has_redirect_location:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    return Page(url, r.status_code)
                kind = r.headers.get("content-type", "text/html").lower().split(";")[0].strip()
                if images:
                    if kind not in _IMAGES:
                        raise _Stop("这个地址不是能用的图片，要 jpg、png、gif 或 bmp")
                elif "html" not in kind and kind != "text/plain" and kind not in also:
                    raise _Stop(f"这个地址不是网页（{kind}）")
                body = _read(r)
                if images and len(body) >= MAX_BYTES:
                    raise _Stop("图片太大，要小于 2 MB")
                return Page(url, r.status_code, body, r.charset_encoding, kind=kind)
            finally:
                r.close()
        raise _Stop("页面跳转次数太多")
    except _Stop as exc:
        return Page(url, error=str(exc))
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, RuntimeError):  # RuntimeError：到点后连接已被关掉
        return Page(url, error="没能连上这个网址")


def fetch_image(url: str, transport: httpx.BaseTransport | None = None) -> Page:
    """取一张图片，内容在 html 里，类型在 kind 里。同样只连公网地址，永不抛错。"""
    page = fetch_page(url, transport, images=True)
    if not page.error and page.status != 200:
        page.error = f"网站没有给图片（HTTP {page.status}）"
    return page


def fetch_page(url: str, transport: httpx.BaseTransport | None = None, images: bool = False, also: tuple[str, ...] = ()) -> Page:
    """抓一个网页，不执行脚本。永不抛错，没抓到的原因写在 error 里。also 是网页以外还要的内容类型。"""
    url = url.strip()
    # 不走系统代理、不复用连接：两者都会让实际连接的地址和查过的不一致
    client = httpx.Client(transport=transport, trust_env=False, headers=_HEADERS, timeout=_STEP_SECONDS,
                          limits=httpx.Limits(max_keepalive_connections=0))
    # 单次收发的超时管不住每秒只给一个字的网站，所以另开线程，到点就断开、不再等
    done: list[Page] = []
    worker = threading.Thread(target=lambda: done.append(_fetch(client, url, images, also)), daemon=True)
    worker.start()
    worker.join(MAX_SECONDS)
    page = done[0] if done else Page(url, error="页面打开太慢，没有读完")
    client.close()
    return page
