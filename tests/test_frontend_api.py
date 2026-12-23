"""页面发的请求要和后端对得上：网址、方法、每个参数放在网址上还是请求体里。

前端的写法从 api.ts 的原文里读，后端以 openapi 为准。只对名字和位置，不对值的类型。读不懂的写法算不通过，不能当成没有问题；
只有 UNTYPED 里的两个，请求体的类型是 Record<string, unknown>，看不出有哪些字段，只对网址和有没有请求体。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"
API = re.sub(r"(?m)^\s*//.*", "", (SRC / "api.ts").read_text(encoding="utf-8"))
BEFORE, OBJECT = API.split("export const api = {")
SEND = re.compile(r"\b(?:req|fetch)(?:<.*?>)?\(")
UNTYPED = ("editFact", "updateProduct")
QUOTES = "'\"`"
SPEC = app.openapi()
ROUTES = {(method.upper(), re.sub(r"\{\w+\}", "{}", path)): op
          for path, ops in SPEC["paths"].items() for method, op in ops.items()}


# ---- 读 api.ts ----

def _string_end(s: str, i: int) -> int:
    """s[i] 是引号，返回这个字符串后面的位置。模板里的 ${…} 可以再套字符串。"""
    quote, i = s[i], i + 1
    while s[i] != quote:
        i = _close(s, i + 1) if quote == "`" and s.startswith("${", i) else i + 1 + (s[i] == "\\")
    return i + 1


def _close(s: str, i: int) -> int:
    """s[i] 是左括号，返回配对的右括号后面的位置。"""
    depth = 0
    while True:
        if s[i] in QUOTES:
            i = _string_end(s, i)
            continue
        depth += (s[i] in "([{") - (s[i] in ")]}")
        i += 1
        if not depth:
            return i


def _parts(s: str) -> list[str]:
    """按最外层的逗号切开。"""
    out, start, i = [], 0, 0
    while i < len(s):
        if s[i] in QUOTES:
            i = _string_end(s, i)
        elif s[i] in "([{":
            i = _close(s, i)
        else:
            if s[i] == ",":
                out.append(s[start:i])
                start = i + 1
            i += 1
    return [p.strip() for p in [*out, s[start:]] if p.strip()]


def _text(expr: str, sometimes: bool = True) -> str:
    """表达式里的字符串连起来。`/a/${id}${x ? `?b=${x}` : ''}` 读成 /a/{}?b={}；sometimes=False 时不算有时才带的 b。"""
    out, i = "", 0
    while i < len(expr):
        if expr[i] not in QUOTES:
            i += 1
            continue
        end = _string_end(expr, i)
        i += 1
        while i < end - 1:
            if expr.startswith("${", i):
                close = _close(expr, i + 1)
                out += sometimes and _text(expr[i + 2:close - 1]) or "{}"
                i = close
            else:
                out += expr[i]
                i += 1
        i = end
    return out


def _fields(expr: str, entry: str) -> dict[str, bool] | None:
    """请求体里有哪些字段：{名字: 是不是一定有}。类型里没写字段的返回 None。"""
    if not expr.startswith("{"):
        at = re.search(rf"\b{expr}: ", entry).end()
        if entry[at] != "{":
            return None
        return {k: not optional for k, optional in re.findall(r"(\w+)(\??):", entry[at:_close(entry, at)])}
    out: dict[str, bool] = {}
    for part in _parts(expr[1:-1]):
        if part.startswith("..."):
            out |= _fields(part[3:], entry) or {}
        else:
            out[re.match(r"\w+", part).group()] = True
    return out


def _calls(api: str) -> list[dict]:
    found = []
    for entry in re.split(r"\n  (?=\w+:)", api)[1:]:
        for m in SEND.finditer(entry):
            url, *opts = _parts(entry[m.end():_close(entry, m.end() - 1) - 1])
            opts = opts[0] if opts else ""
            path = "/api" + _text(url).removeprefix("{}")
            names, always = (re.findall(r"[?&](\w+)=", x) + ["product_id"] * ("withP(" in url) for x in (path, _text(url, False)))
            method = re.search(r"(?:method: |jsonBody\()'(\w+)'", opts)
            call = {"name": entry.split(":")[0], "method": method.group(1) if method else "看不出的方法" if opts else "GET",
                    "path": path.split("?")[0], "query": {k: k in always for k in names}, "kind": None, "fields": {}}
            if opts.startswith("jsonBody("):
                call |= {"kind": "application/json", "fields": _fields(_parts(opts[len("jsonBody("):-1])[1], entry)}
            elif at := opts.find("JSON.stringify(") + 1:
                start = at - 1 + len("JSON.stringify")
                call |= {"kind": "application/json" if "'Content-Type': 'application/json'" in opts else "没写类型的文字",
                         "fields": _fields(opts[start + 1:_close(opts, start) - 1], entry)}
            elif "body:" in opts:  # FormData
                call |= {"kind": "multipart/form-data", "fields": dict.fromkeys(re.findall(r"\.append\('(\w+)'", entry), True)}
            found.append(call)
    return found


CALLS = [c for c in _calls(OBJECT) if c["method"] != "GET"]


# ---- 对照后端 ----

def _problems(call: dict) -> list[str]:
    op = ROUTES.get((call["method"], call["path"]))
    if not op:
        return ["后端没有这个接口"]
    query = {p["name"]: p["required"] for p in op.get("parameters", []) if p["in"] == "query"}
    out = [f"网址上缺 {k}" for k, needed in query.items() if needed and not call["query"].get(k)]
    out += [f"网址上的 {k} 后端不认" for k in call["query"] if k not in query]
    body = op.get("requestBody")
    if not body:
        return out + (["后端不收请求体"] if call["kind"] else [])
    if call["kind"] not in body["content"]:
        return [*out, f"请求体应该是 {'、'.join(body['content'])}，现在是 {call['kind']}"]
    schema = body["content"][call["kind"]]["schema"]
    schema = SPEC["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    if call["fields"] is None:
        return out + ([] if call["name"] in UNTYPED else ["看不出请求体里有哪些字段"])
    out += [f"请求体里缺 {k}" for k in schema.get("required", []) if not call["fields"].get(k)]
    return out + [f"请求体里的 {k} 后端不认" for k in call["fields"] if k not in schema["properties"]]


def test_every_write_call_was_read():
    """在 api 外面另写函数发请求、或给 req 再包一层，上面就读不到了，不能悄悄少查几个。"""
    assert len(SEND.findall(BEFORE)) == 4, "api 外面只能有 req 的定义，和 req、saveFile、authorizedBlobUrl 里的三处 fetch"
    assert len(CALLS) > 50


def test_pages_do_not_send_requests_on_their_own():
    direct = [p.name for p in SRC.rglob("*.ts*") if p.name != "api.ts"
              and re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon", p.read_text(encoding="utf-8"))]
    assert not direct, "请求都写在 api.ts 里，这里才查得到"


@pytest.mark.parametrize("call", CALLS, ids=[c["name"] for c in CALLS])
def test_write_call_matches_the_backend(call):
    assert _problems(call) == []


@pytest.mark.parametrize("line", [
    "() => req('/facts', jsonBody('POST', { fact, fact_type, source_url, product_id }))",  # 产品编号放错了地方
    "(id: string) => req(`/deploy?draftId=${id}`, { method: 'POST' })",
    "(id: string) => req(`/deploy${id ? `?draft_id=${id}` : ''}`, { method: 'POST' })",  # 必填的有时不带
    "(id: string) => req(`/deploy?draft_id=${id}`, { method: 'PUT' })",
    "(id: string, method: string) => req(`/deploy?draft_id=${id}`, { method })",  # 看不出是什么方法
    "(id: string, on: boolean) => req(`/deploy?draft_id=${id}`, jsonBody(on ? 'POST' : 'DELETE', {}))",
    "(b: { fact?: string; fact_type: string; source_url: string }) => req(withP('/facts'), jsonBody('POST', b))",
    "(b: Record<string, unknown>) => req(withP('/facts'), jsonBody('POST', b))",  # 看不出有哪些字段
])
def test_a_wrong_call_is_caught(line):
    """上面全过不等于查得出错，所以拿写错的、读不懂的各试一遍。"""
    [call] = _calls("\n  x: " + line + ",\n};")
    assert _problems(call)


# ---- 真的执行 api.ts ----

def _node_reads_ts() -> bool:
    node = shutil.which("node")
    return bool(node) and subprocess.run([node, "-p", "!!process.features.typescript"], capture_output=True,
                                         text=True).stdout.strip() == "true"


@pytest.mark.skipif(not _node_reads_ts(), reason="要能直接运行 ts 的 node（22.18 以上）")
def test_rejected_fields_are_named_in_the_error():
    """内容不合规定时后端给的 detail 是一个列表，直接当文字用会显示成 [object Object]。"""
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"}).json()["token"]
        rejected = client.post("/api/facts?product_id=p-1", json={"fact": 1}, headers={"Authorization": f"Bearer {token}"})
    assert rejected.status_code == 422 and isinstance(rejected.json()["detail"], list)
    script = """
        globalThis.localStorage = { getItem: () => null };
        const [url, ...bodies] = process.argv.slice(1);
        const { api } = await import(url);
        for (const body of bodies) {
          globalThis.fetch = async () => new Response(body, { status: 422 });
          await api.addFact({}).catch((e) => console.log(e.message));
        }"""
    r = subprocess.run(["node", "--input-type=module", "-e", script, (SRC / "api.ts").as_uri(), rejected.text,
                        json.dumps({"detail": "来源不能为空"})], capture_output=True, text=True, encoding="utf-8")
    listed, plain = r.stdout.splitlines() or [r.stderr, ""]
    assert "fact_type 没有填" in listed and "source_url 没有填" in listed and "fact：" in listed and "object" not in listed
    assert plain == "来源不能为空"
