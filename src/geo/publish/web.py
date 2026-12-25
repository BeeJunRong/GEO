"""给客户自己网站发请求（docs/29 §11）。网址是人填的，不可信：只连公网地址，直接连查过的那个，不跟跳转。

和客户账号平台不同，这里的请求可以重发：发之前查得出有没有发过，或者对方按幂等键去重。
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from ..diagnosis.fetch import _checked, _read, _Stop
from .platforms.base import TIMEOUT_S, AccountTrouble, Again, Refused


def send(method: str, url: str, headers: dict[str, str], body: bytes = b"") -> Any:
    """发一个请求，返回网站给的 JSON；收下了但不是 JSON 的返回 None。报错里不带网址和请求内容。"""
    try:
        target, origin = _checked(url)
    except _Stop as exc:
        raise Refused(str(exc)) from None
    except (httpx.InvalidURL, ValueError):
        raise Refused("网址不对") from None
    except OSError:
        raise Again("连不上网站：域名解析不到", maybe=False) from None
    try:
        with httpx.Client(trust_env=False, timeout=TIMEOUT_S) as client:
            with client.stream(method, target, content=body or None,
                               headers={**headers, "Host": origin.netloc.decode("ascii"), "Accept": "application/json", "Accept-Encoding": "identity"},
                               extensions={"sni_hostname": origin.raw_host.decode("ascii")}) as r:
                code = r.status_code
                raw = _read(r) if 200 <= code < 300 else b""
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:  # 请求没有出去
        raise Again(f"连不上网站（{type(exc).__name__}）", maybe=False) from None
    except Exception as exc:  # noqa: BLE001
        raise Again(f"和网站的连接断了或超时（{type(exc).__name__}）", maybe=True) from None
    if code in (401, 403, 429):
        raise AccountTrouble(f"网站拒绝了请求（HTTP {code}）", code)
    if code >= 500:
        raise Again(f"网站出错（HTTP {code}）", maybe=True)
    if 300 <= code < 400:
        raise Refused(f"网址会跳转（HTTP {code}），请填跳转以后的地址")
    if not 200 <= code < 300:
        raise Refused(f"网站没有收下（HTTP {code}）")
    try:
        return json.loads(raw)
    except ValueError:
        return None
