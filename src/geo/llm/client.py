"""LLM 单次调用封装（M3）。OpenAI 兼容 /chat/completions。无循环。

连通性未验证（R-05）：probe() 探活；落地/使用前先探。密钥走 .env，不进代码。
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from ..config import get_settings


class LLMError(RuntimeError):
    pass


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


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {llm_conf()[2]}"}


def probe(timeout: float = 8.0) -> tuple[bool, str]:
    """探活：GET /models（OpenAI 兼容）。返回 (可达, 说明)。"""
    base = llm_conf()[0]
    if not base:
        return False, "LLM_BASE_URL 未配置"
    try:
        with httpx.Client(base_url=base, timeout=timeout, headers=_headers()) as c:
            r = c.get("/models")
            return r.status_code < 500, f"HTTP {r.status_code}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:120]


def complete_json(system: str, user: str, model: str | None = None,
                  timeout: float = 60.0) -> dict[str, Any]:
    """单次调用，要求 JSON 输出。无循环（重试由调用方有界控制）。"""
    base, mdl, _ = llm_conf()
    if not base:
        raise LLMError("LLM_BASE_URL 未配置")
    payload = {
        "model": model or mdl,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    try:
        with httpx.Client(base_url=base, timeout=timeout, headers=_headers()) as c:
            r = c.post("/chat/completions", json=payload)
    except httpx.HTTPError as e:  # 传输错误包装为 LLMError，避免裸 500
        raise LLMError(f"LLM 传输错误: {str(e)[:150]}") from e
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


def stream_chat(system: str, user: str, model: str | None = None,
                timeout: float = 120.0):
    """流式单次调用：逐 token yield 内容片段。仅传输方式，不增加生成式调用次数。"""
    base, mdl, _ = llm_conf()
    if not base:
        raise LLMError("LLM_BASE_URL 未配置")
    payload = {
        "model": model or mdl,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "stream": True, "temperature": 0.2,
    }
    with httpx.Client(base_url=base, timeout=timeout, headers=_headers()) as c:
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