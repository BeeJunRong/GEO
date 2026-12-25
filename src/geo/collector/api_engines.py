"""官方 API 通道：DeepSeek、通义千问、豆包、Kimi、腾讯混元、文心一言。每次只问一句，不带历史，不加系统提示。

接口细节、官方文档链接和查询日期见 docs/27。没有密钥，还没有真实调用过。
"""
from __future__ import annotations

import json
import os
import re
import time
from functools import lru_cache
from typing import Any, Callable, NamedTuple

import httpx

from .answers import Answer, CollectError

DEADLINE_S = 180.0  # 一次提问的总时限。DeepSeek 等待时会不停发空行，只设读超时拦不住


def _deepseek_body(model: str, question: str) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": question}], "stream": False,
            "thinking": {"type": "disabled"},
            "tools": [{"type": "deepseek_web_search"}]}  # 搜不搜由模型自己定，官方不支持强制


def _deepseek_parse(model: str, data: dict[str, Any]) -> tuple[Answer, str | None]:
    """返回（回答，结束原因）。"""
    choice = data["choices"][0]
    msg, usage = choice["message"], data.get("usage") or {}
    calls = [c for step in msg.get("server_tool_calls") or [] for c in step.get("calls") or []]
    all_failed = bool(calls) and all(c.get("status") == "failed" for c in calls)
    return Answer(
        text=msg.get("content") or "", model=data.get("model") or model,
        cited_urls=[a["url_citation"]["url"] for a in msg.get("annotations") or [] if a.get("type") == "url_citation"],
        cited_urls_status="unavailable" if all_failed else "ok",
        usage={"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens"),
               "search_count": (usage.get("server_tool_use") or {}).get("tool_search", 0)}), choice.get("finish_reason")


def _qwen_body(model: str, question: str) -> dict[str, Any]:
    return {"model": model, "input": {"messages": [{"role": "user", "content": [{"text": question}]}]},
            "parameters": {"result_format": "message", "enable_thinking": False, "enable_search": True,
                           "search_options": {"forced_search": False, "enable_source": True}}}


def _qwen_parse(model: str, data: dict[str, Any]) -> tuple[Answer, str | None]:
    out = data["output"]
    choice = out["choices"][0]
    content, usage = choice["message"].get("content"), data.get("usage") or {}
    if isinstance(content, list):
        content = "".join(part.get("text") or "" for part in content)
    # 没有搜索结果时，结合平台用量判断是否发起搜索。
    found = (out.get("search_info") or {}).get("search_results") or []
    return Answer(
        text=content or "", model=model,
        cited_urls=[r["url"] for r in found],
        cited_urls_status="ok" if found else "unavailable",
        usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
               "search_count": ((usage.get("plugins") or {}).get("search") or {}).get("count", 0)}), choice.get("finish_reason")


def _chat_body(**search: Any) -> Callable[[str, str], dict[str, Any]]:
    """豆包、混元、文心的对话接口长得一样，只有联网搜索的开关不同。思考都关掉。"""
    def body(model: str, question: str) -> dict[str, Any]:
        return {"model": model, "messages": [{"role": "user", "content": question}], "stream": False,
                "thinking": {"type": "disabled"}, "web_search_options": dict(search)}
    return body


def _chat(model: str, data: dict[str, Any], urls: list[str], searched: int, status: str) -> tuple[Answer, str | None]:
    choice, usage = data["choices"][0], data.get("usage") or {}
    return Answer(
        text=choice["message"].get("content") or "", model=data.get("model") or model, cited_urls=urls, cited_urls_status=status,
        usage={"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens"),
               "search_count": searched}), choice.get("finish_reason")


def _doubao_parse(model: str, data: dict[str, Any]) -> tuple[Answer, str | None]:
    """annotations 只在正文引用了网页时才有，没有就是没引用。"""
    urls = [a["url_citation"]["url"] for a in data["choices"][0]["message"].get("annotations") or [] if a.get("type") == "url_citation"]
    searched = ((data.get("usage") or {}).get("tool_usage") or {}).get("web_search", 0)
    return _chat(model, data, urls, searched, "ok")


def _hunyuan_parse(model: str, data: dict[str, Any]) -> tuple[Answer, str | None]:
    """两份官方文档写的位置不一样：先看 message 里的，没有再看最外层的。模型没去搜时，两处都没有。"""
    found = data["choices"][0]["message"].get("search_results") or (data.get("search_info") or {}).get("search_results") or []
    searched = ((data.get("usage") or {}).get("tool_usage") or {}).get("web_search_call", 0)
    return _chat(model, data, [r["url"] for r in found], searched, "ok" if found or not searched else "unavailable")


def _ernie_parse(model: str, data: dict[str, Any]) -> tuple[Answer, str | None]:
    """来源列表和搜索用量独立解析。"""
    found = data["choices"][0]["message"].get("search_results") or []
    searched = ((data.get("usage") or {}).get("prompt_tokens_details") or {}).get("web_search", 0)
    return _chat(model, data, [r["url"] for r in found], searched, "ok" if found else "unavailable")


def _kimi_body(model: str, question: str) -> dict[str, Any]:
    """思考关不掉，用最低一档。不带 include 就不返回来源。"""
    return {"model": model, "input": question, "stream": False, "reasoning": {"effort": "low"},
            "tools": [{"type": "web_search"}], "include": ["web_search_call.action.sources"]}


def _kimi_parse(model: str, data: dict[str, Any]) -> tuple[Answer, str | None]:
    out, usage = data["output"], data.get("usage") or {}
    calls = [x for x in out if x.get("type") == "web_search_call"]
    urls = [s["url"] for x in calls for s in (x.get("action") or {}).get("sources") or []]
    text = "".join(c.get("text") or "" for x in out if x.get("type") == "message" for c in x["content"] if c.get("type") == "output_text")
    status, why = data["status"], (data.get("incomplete_details") or {}).get("reason")
    return Answer(
        text=text, model=data.get("model") or model, cited_urls=urls, cited_urls_status="ok" if urls or not calls else "unavailable",
        usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
               "search_count": len(calls)}), "stop" if status == "completed" else why or status


class Engine(NamedTuple):
    url: str
    key_env: str
    model: str
    body: Callable[[str, str], dict[str, Any]]
    parse: Callable[[str, dict[str, Any]], tuple[Answer, str | None]]


ENGINES = {
    "deepseek_api": Engine("https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY",
                           "deepseek-flash", _deepseek_body, _deepseek_parse),
    # 来源只有 DashScope 协议会返回，OpenAI 兼容接口拿不到，所以不用兼容接口
    "qwen_api": Engine("https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
                       "DASHSCOPE_API_KEY", "qwen3.7-plus", _qwen_body, _qwen_parse),
    "doubao_api": Engine("https://ark.cn-beijing.volces.com/api/v3/chat/completions", "ARK_API_KEY",
                         "doubao-seed-2-2-turbo-261215", _chat_body(), _doubao_parse),
    "kimi_api": Engine("https://api.moonshot.cn/v1/responses", "MOONSHOT_API_KEY", "kimi-k3.1-pro", _kimi_body, _kimi_parse),
    "hunyuan_api": Engine("https://tokenhub.tencentmaas.com/v1/chat/completions", "TOKENHUB_API_KEY",
                          "hy4", _chat_body(enable=True), _hunyuan_parse),
    "ernie_api": Engine("https://qianfan.baidubce.com/v2/chat/completions", "QIANFAN_API_KEY",
                        "ernie-5.5-flash-preview", _chat_body(search_mode="auto"), _ernie_parse),
}


# 仅描述现有请求模板，不代表已用真实账号验证过平台能力。
FORCED_TEMPLATES = frozenset({"qwen_api", "ernie_api"})


def prepare_request(platform: str, question: str, *, mode: str = "native") -> dict[str, Any]:
    """离线预览和实际发送共用同一个请求构造入口，不读取凭证。"""
    if platform not in ENGINES or mode not in ("native", "forced"):
        raise ValueError("未知的 API 平台或模式")
    if not question.strip():
        raise ValueError("问题不能为空")
    if mode == "forced" and platform not in FORCED_TEMPLATES:
        raise ValueError("该平台尚未接入强制搜索参数")
    engine = ENGINES[platform]
    body = engine.body(engine.model, question)
    if mode == "forced":
        if platform == "qwen_api":
            body["parameters"]["search_options"]["forced_search"] = True
        else:
            body["web_search_options"] = {"search_mode": "required"}
    return body


def api_capabilities() -> list[dict[str, Any]]:
    """配置状态不代表鉴权成功，不能据此判断是否真的联网。"""
    return [{"platform": name, "model": engine.model, "key_env": engine.key_env,
             "configured": has_key(name), "forced_template": name in FORCED_TEMPLATES}
            for name, engine in ENGINES.items()]


def has_key(platform: str) -> bool:
    return bool(os.environ.get(ENGINES[platform].key_env, "").strip())


def api_key(platform: str) -> str:
    if not has_key(platform):
        raise CollectError("no_api_key", pause="auth")
    return os.environ[ENGINES[platform].key_env].strip()


@lru_cache
def _client() -> httpx.Client:
    """整个进程共用一个，省掉每次重新加载证书。"""
    return httpx.Client()


def _post(url: str, key: str, body: dict[str, Any]) -> tuple[int, bytes]:
    deadline = time.monotonic() + DEADLINE_S
    try:
        with _client().stream("POST", url, json=body, headers={"Authorization": f"Bearer {key}"},
                              timeout=httpx.Timeout(DEADLINE_S, connect=10)) as r:
            chunks = []
            for chunk in r.iter_bytes():
                chunks.append(chunk)
                if time.monotonic() > deadline:
                    raise CollectError("timeout")
            return r.status_code, b"".join(chunks)
    except httpx.TimeoutException:
        raise CollectError("timeout") from None
    except httpx.HTTPError as exc:
        raise CollectError(f"network_{type(exc).__name__}") from None


def _raise_api_error(status: int, data: Any) -> None:
    """只留状态码和错误代码。对方的原话里可能带着密钥，不往下传；错误代码里有数字的也不要。"""
    data = data if isinstance(data, dict) else {}
    err = data.get("error")
    code = str((err.get("code") if isinstance(err, dict) else data.get("code")) or "")
    code = code if re.fullmatch(r"[A-Za-z_.\-]{1,60}", code) else ""
    broke = code == "Arrearage" or isinstance(err, dict) and err.get("type") == "exceeded_current_quota_error"  # 百炼欠费返回 400，Kimi 欠费返回 429
    pause = None
    if broke:
        pause = "auth"
    elif status == 429:
        pause = "rate_limited"
    elif status in (401, 402, 403):
        pause = "auth"
    raise CollectError(f"http_{status}" + (f":{code}" if code else ""), pause=pause)


def ask(platform: str, question: str, *, mode: str = "native") -> Answer:
    """问一句，返回回答。没拿到完整回答就抛 CollectError，不返回半截内容。"""
    body = prepare_request(platform, question, mode=mode)
    e = ENGINES[platform]
    key = api_key(platform)
    t0 = time.monotonic()
    status, raw = _post(e.url, key, body)
    try:
        data = json.loads(raw)
    except ValueError:
        if status == 200:
            raise CollectError("bad_json") from None
        data = None
    if status != 200 or (isinstance(data, dict) and data.get("error")):  # DeepSeek 生成失败时也返回 200
        _raise_api_error(status, data)
    try:
        ans, reason = e.parse(e.model, data)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise CollectError("bad_response") from None
    if reason != "stop":  # 只收说完的回答。截断、被审核拦下的，都算没采到
        raise CollectError(f"unfinished_{reason}", usage=ans.usage)
    if not ans.text.strip():
        raise CollectError("empty_answer", usage=ans.usage)
    ans.cited_urls = list(dict.fromkeys(ans.cited_urls))
    ans.latency_s = round(time.monotonic() - t0, 2)
    # 缺失计量字段与显式的 0 不同，不能用费用估算的默认值判断。
    usage = data.get("usage") or {}
    counters = {
        "qwen_api": ("plugins", "search", "count"),
        "ernie_api": ("prompt_tokens_details", "web_search"),
        "doubao_api": ("tool_usage", "web_search"),
        "hunyuan_api": ("tool_usage", "web_search_call"),
        "deepseek_api": ("server_tool_use", "tool_search"),
    }
    count = usage
    for field in counters.get(platform, ()):
        count = count.get(field) if isinstance(count, dict) else None
    if platform == "kimi_api":
        count = ans.usage["search_count"]
    if ans.cited_urls or (isinstance(count, (float, int)) and count > 0):
        ans.search_state = "searched"
    elif count == 0:
        ans.search_state = "not_searched"
        if platform in FORCED_TEMPLATES:
            ans.cited_urls_status = "ok"
    ans.raw = data
    return ans
