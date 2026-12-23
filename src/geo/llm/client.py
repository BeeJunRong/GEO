"""LLM 单次调用封装（M3）。OpenAI 兼容 /chat/completions。无循环。

连通性未验证（R-05）：probe() 探活；落地/使用前先探。密钥走 .env，不进代码。
提示词里有客户资料，只发给允许名单里的地址（LLM_ALLOWED_HOSTS，docs/28），每次调用都检查。
"""
from __future__ import annotations

import json
import threading
from ipaddress import ip_address, ip_network
from typing import Any

import httpx

from ..config import get_settings


class LLMError(RuntimeError):
    pass


CONNECT_S = 10.0  # 建立连接最多等多久。主机不通时，不能也等满读取的 300 秒

_failed = threading.local()


def service_failures() -> tuple[int, int]:
    """这个线程里到现在为止，(连不上或服务报错, 超时) 各有几次。前后各取一次相减，就知道中间有没有。

    打分时调用失败都记「没测到」，不往外抛；要靠它区分是服务的问题，还是模型答得不好。
    """
    return getattr(_failed, "down", 0), getattr(_failed, "slow", 0)


def service_replies() -> int:
    """这个线程里到现在为止，模型服务有过几次回应，内容能不能用不管。"""
    return getattr(_failed, "replies", 0)


def _count_failure(slow: bool) -> None:
    down, late = service_failures()
    _failed.down, _failed.slow = (down, late + 1) if slow else (down + 1, late)


def llm_conf() -> tuple[str, str, str]:
    """生效配置：settings 集合（Web 可编辑）覆盖 .env。返回 (base_url, model, api_key)。"""
    s = get_settings()
    base, model, key = s.llm_base_url, s.llm_model, s.llm_api_key
    try:
        from ..db import col
        d = col("settings").find_one({"_id": "llm"}) or {}
        base = d.get("base_url") or base
        model = d.get("model") or model
        key = d.get("api_key") or key
    except Exception:  # noqa: BLE001  # 库不可达时退回 .env
        pass
    return base, model, key


_PRIVATE_NAMES = ("localhost", "host.docker.internal")  # 后者是容器里访问宿主机用的名字
_PRIVATE_NETS = [ip_network(n) for n in
                 ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")]


def _host_allowed(host: str, allowed: str) -> bool:
    """名单每项是 private（本机和内网）、域名、IP 或网段。

    只比对写出来的地址，不解析域名：装了代理软件的机器上，云端域名也可能解析成内网 IP。
    """
    try:
        ip = ip_address(host)
    except ValueError:
        ip = None
    for item in (x.strip().lower() for x in allowed.split(",")):
        if item == "private":
            if host in _PRIVATE_NAMES or (ip and any(ip in net for net in _PRIVATE_NETS)):
                return True
        elif item == host:
            return True
        elif ip and "/" in item:
            try:
                if ip in ip_network(item, strict=False):
                    return True
            except ValueError:  # 这一项写错了，按没写处理
                pass
    return False


def _host(base: str) -> str:
    """用 httpx 解析，保证检查的和真正连接的是同一个主机。写得不对返回空串。"""
    try:
        url = httpx.URL(base)
        return url.host if url.scheme in ("http", "https") else ""
    except (httpx.InvalidURL, ValueError):  # 写错的国际化域名（xn--…）取 host 时才报错
        return ""


def is_local(base: str) -> bool:
    """模型在不在本机或内网。只认内网 IP 和本机的名字，和允许名单怎么写无关。"""
    return _host_allowed(_host(base), "private")


def check_base_url(base: str) -> None:
    """地址不在允许名单里就抛 LLMError。"""
    host = _host(base)
    if not host:
        raise LLMError("模型地址要以 http:// 或 https:// 开头，例如 http://127.0.0.1:8011/v1")
    if not _host_allowed(host, get_settings().llm_allowed_hosts):
        raise LLMError(f"模型地址 {host} 不在允许名单里，默认只能用本机和内网的模型。"
                       "确实要用它，请管理员把它加到 .env 的 LLM_ALLOWED_HOSTS 里再重启")


def _client(timeout: float) -> httpx.Client:
    base, _, key = llm_conf()
    if not base:
        raise LLMError("LLM_BASE_URL 未配置")
    check_base_url(base)
    # 不跟随跳转、不走系统代理：这两样都会把内容送到没检查过的地址
    return httpx.Client(base_url=base, timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_S)),
                        headers={"Authorization": f"Bearer {key}"} if key else {}, follow_redirects=False, trust_env=False)


def probe(timeout: float = 8.0) -> tuple[bool, str]:
    """探活：GET /models（OpenAI 兼容）。返回 (可达, 说明)。"""
    try:
        with _client(timeout) as c:
            r = c.get("/models")
            if r.is_redirect:
                return False, f"HTTP {r.status_code}，这个地址会跳转到别处，请直接填最终地址"
            return r.status_code < 500, f"HTTP {r.status_code}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:120]


def _thinking() -> dict[str, str]:
    """有的模型默认先想很久再答，会超时。Ollama 上填 none 可以关掉。"""
    effort = get_settings().llm_reasoning_effort
    return {"reasoning_effort": effort} if effort else {}


def complete_json(system: str, user: str, model: str | None = None,
                  timeout: float = 300.0, temperature: float = 0.2, effort: str | None = None) -> dict[str, Any]:
    """单次调用，要求 JSON 输出。无循环（重试由调用方有界控制）。effort 只管这一次，不填就按 .env 的设置。"""
    payload = {
        "model": model or llm_conf()[1],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "temperature": temperature,
    }
    try:
        with _client(timeout) as c:
            r = c.post("/chat/completions", json={**payload, **({"reasoning_effort": effort} if effort else _thinking())})
            if effort and r.status_code == 400:  # 有的服务不认这个设置，直接退回来，模型还没有开始答
                r = c.post("/chat/completions", json={**payload, **_thinking()})
    except httpx.HTTPError as e:  # 传输错误包装为 LLMError，避免裸 500
        _count_failure(isinstance(e, httpx.TimeoutException) and not isinstance(e, httpx.ConnectTimeout))
        raise LLMError(f"LLM 传输错误: {str(e)[:150]}") from e
    if r.status_code in (401, 402, 403, 404, 429) or r.status_code >= 500:  # 密钥失效、欠费、模型名写错：哪一条都调不通
        _count_failure(slow=False)
    else:
        _failed.replies = service_replies() + 1
    if r.status_code != 200:
        raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:200]}")
    content = r.json()["choices"][0]["message"]["content"]
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start >= 0 and end > start:
            return json.loads(content[start:end + 1])
        raise LLMError("LLM 输出非 JSON") from None


def complete_json_on_page(system: str, user: str) -> dict[str, Any]:
    """在网页请求里等模型用这个。写内容一次请求最多调两回，加上抓网页，合计要小于 frontend/nginx.conf 的 600 秒。"""
    return complete_json(system, user, timeout=240.0)


def complete_json_at_once(system: str, user: str, timeout: float) -> dict[str, Any]:
    """不让模型先思考，直接答。只有出题用：先思考再写 20 题，380 秒也可能写不完（docs/18 §4）。"""
    return complete_json(system, user, timeout=timeout, effort="none")


def stream_chat(system: str, user: str, model: str | None = None,
                timeout: float = 120.0):
    """流式单次调用：逐 token yield 内容片段。仅传输方式，不增加生成式调用次数。"""
    payload = {
        "model": model or llm_conf()[1],
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "stream": True, "temperature": 0.2, **_thinking(),
    }
    with _client(timeout) as c:
        with c.stream("POST", "/chat/completions", json=payload) as r:
            if r.status_code != 200:
                raise LLMError(f"LLM HTTP {r.status_code}")
            for line in r.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                delta = (obj.get("choices") or [{}])[0].get("delta", {}).get("content")
                if delta:
                    yield delta