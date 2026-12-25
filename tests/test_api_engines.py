"""官方 API 通道：用本机的假 HTTP 服务走一遍成功和各种失败。没有调用过真实接口。"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from geo.collector import api_engines
from geo.collector.answers import CollectError, save_answer
from geo.db import col

DEEPSEEK_OK = {
    "model": "deepseek-flash",
    "choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": "甲品牌的眼线笔可以看看。",
        "annotations": [
            {"type": "url_citation", "url_citation": {"url": "https://a.example.com/1", "title": "甲"}},
            {"type": "url_citation", "url_citation": {"url": "https://a.example.com/1", "title": "甲"}},
            {"type": "url_citation", "url_citation": {"url": "https://b.example.com/2", "title": "乙"}}],
        "server_tool_calls": [{"index": 0, "calls": [
            {"type": "deepseek_web_search", "status": "completed",
             "sources": [{"type": "url", "url": "https://c.example.com/没被引用"}]}]}]}}],
    "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "server_tool_use": {"tool_search": 2}},
}
QWEN_OK = {
    "request_id": "r-1",
    "output": {
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "甲品牌的眼线笔可以看看。"}}],
        "search_info": {"search_results": [{"index": 1, "title": "甲", "url": "https://a.example.com/1"},
                                           {"index": 2, "title": "乙", "url": "https://b.example.com/2"}]}},
    "usage": {"input_tokens": 1200, "output_tokens": 300, "plugins": {"search": {"count": 1}}},
}
OK = {"deepseek_api": DEEPSEEK_OK, "qwen_api": QWEN_OK}


def _chat_ok(message, usage):
    return {"model": "m", "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "甲品牌的眼线笔可以看看[1]。", **message}}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 300, **usage}}


FOUND = [{"index": 1, "url": "https://a.example.com/1", "title": "甲"}, {"index": 2, "url": "https://b.example.com/2", "title": "乙"}]
NEW = {
    "doubao_api": _chat_ok({"annotations": [{"type": "url_citation", "url_citation": {"title": "x", "url": r["url"]}} for r in FOUND]}, {"tool_usage": {"web_search": 1}}),
    "hunyuan_api": _chat_ok({"search_results": FOUND}, {"tool_usage": {"web_search_call": 1}}),
    "ernie_api": _chat_ok({"search_results": FOUND}, {"prompt_tokens_details": {"web_search": 1}}),
    "kimi_api": {"model": "m", "status": "completed", "error": None, "incomplete_details": None, "output": [
        {"type": "web_search_call", "status": "completed", "action": {"type": "search", "sources": [{"type": "url", **r} for r in FOUND]}},
        {"type": "message", "content": [{"type": "output_text", "text": "甲品牌的眼线笔可以看看[1]。", "annotations": []}]}],
        "usage": {"input_tokens": 1200, "output_tokens": 300}},
}
FOUR = pytest.mark.parametrize("platform", list(NEW))
KEYS = {p: e.key_env for p, e in api_engines.ENGINES.items()}
BOTH = pytest.mark.parametrize("platform", ["deepseek_api", "qwen_api"])


@pytest.fixture()
def server(monkeypatch):
    """假服务：st.reply 决定怎么回，st.seen 记下收到的请求。"""
    st = SimpleNamespace(reply=None, seen=[])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            st.seen.append((self.headers.get("Authorization"), json.loads(body)))
            st.reply(self)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
    for platform, env in KEYS.items():
        monkeypatch.setenv(env, "test-key")
        monkeypatch.setitem(api_engines.ENGINES, platform, api_engines.ENGINES[platform]._replace(
            url=f"http://127.0.0.1:{srv.server_port}/"))
    yield st
    srv.shutdown()
    srv.server_close()


def _json(status, data, cut=0):
    raw = json.dumps(data, ensure_ascii=False).encode()
    raw = raw[:len(raw) - cut]

    def reply(h):
        h.send_response(status)
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)
    return reply


def _changed(platform, change):
    data = json.loads(json.dumps(OK[platform]))
    change(data["choices"][0] if platform == "deepseek_api" else data["output"]["choices"][0], data)
    return data


def _fails(platform) -> CollectError:
    with pytest.raises(CollectError) as e:
        api_engines.ask(platform, "眼线笔怎么选")
    return e.value


# ---- 成功 ----
def test_deepseek_answer_and_request(server):
    server.reply = _json(200, DEEPSEEK_OK)
    a = api_engines.ask("deepseek_api", "眼线笔怎么选")
    assert (a.text, a.model) == ("甲品牌的眼线笔可以看看。", "deepseek-flash")
    assert a.cited_urls == ["https://a.example.com/1", "https://b.example.com/2"]  # 去重，只算真正引用的
    assert a.cited_urls_status == "ok"
    assert a.usage == {"input_tokens": 1200, "output_tokens": 300, "search_count": 2}
    assert a.latency_s >= 0 and a.raw == DEEPSEEK_OK
    auth, body = server.seen[0]
    assert auth == "Bearer test-key"
    assert body["tools"] == [{"type": "deepseek_web_search"}]
    assert body["messages"] == [{"role": "user", "content": "眼线笔怎么选"}]


def test_qwen_answer_and_request(server):
    server.reply = _json(200, QWEN_OK)
    a = api_engines.ask("qwen_api", "眼线笔怎么选")
    assert a.text == "甲品牌的眼线笔可以看看。" and a.cited_urls_status == "ok"
    assert a.cited_urls == ["https://a.example.com/1", "https://b.example.com/2"]
    assert a.usage == {"input_tokens": 1200, "output_tokens": 300, "search_count": 1}
    p = server.seen[0][1]["parameters"]
    assert p["enable_search"] is True and p["search_options"] == {"forced_search": False, "enable_source": True}


def test_qwen_list_content(server):
    server.reply = _json(200, _changed("qwen_api", lambda c, d: c["message"].update(
        content=[{"text": "前半段"}, {"text": "后半段"}])))
    assert api_engines.ask("qwen_api", "问").text == "前半段后半段"


def test_deepseek_keepalive_blank_lines(server):
    raw = json.dumps(DEEPSEEK_OK).encode()

    def reply(h):
        h.send_response(200)
        h.end_headers()
        h.wfile.write(b"\n\n\n" + raw)
    server.reply = reply
    assert api_engines.ask("deepseek_api", "问").text


# ---- 来源拿不到时要说明，不能当成「没有引用」 ----
def test_qwen_without_search_info_is_unavailable(server):
    server.reply = _json(200, _changed("qwen_api", lambda c, d: d["output"].pop("search_info")))
    a = api_engines.ask("qwen_api", "问")
    assert (a.cited_urls, a.cited_urls_status) == ([], "unavailable")


def test_qwen_empty_search_results_is_unavailable(server):
    """官方文档：搜索被限流时，search_info 可能照样返回，只是 search_results 是空的。"""
    server.reply = _json(200, _changed("qwen_api", lambda c, d: d["output"]["search_info"].update(search_results=[])))
    a = api_engines.ask("qwen_api", "问")
    assert (a.cited_urls, a.cited_urls_status) == ([], "unavailable")


def test_deepseek_failed_search_is_unavailable(server):
    def change(c, d):
        c["message"].pop("annotations")
        c["message"]["server_tool_calls"][0]["calls"] = [{"type": "deepseek_web_search", "status": "failed"}]
    server.reply = _json(200, _changed("deepseek_api", change))
    assert api_engines.ask("deepseek_api", "问").cited_urls_status == "unavailable"


def test_deepseek_chose_not_to_search(server):
    def change(c, d):
        c["message"].pop("annotations")
        c["message"].pop("server_tool_calls")
        d["usage"].pop("server_tool_use")
    server.reply = _json(200, _changed("deepseek_api", change))
    a = api_engines.ask("deepseek_api", "问")
    assert (a.cited_urls, a.cited_urls_status, a.usage["search_count"]) == ([], "ok", 0)


# ---- 失败 ----
@BOTH
@pytest.mark.parametrize("status,pause", [(429, "rate_limited"), (401, "auth"), (402, "auth"), (403, "auth"),
                                          (500, None), (503, None), (400, None)])
def test_http_errors(server, platform, status, pause):
    server.reply = _json(status, {"error": {"message": "Your api key: test-key is invalid", "code": "some_code"}})
    err = _fails(platform)
    assert (err.pause, str(err)) == (pause, f"http_{status}:some_code")  # 不带原话：里面可能有密钥


@BOTH
def test_key_in_error_code_is_dropped(server, platform):
    server.reply = _json(500, {"error": {"code": "abcd1234efgh"}, "code": "abcd1234efgh"})
    assert str(_fails(platform)) == "http_500"


def test_qwen_arrears_pauses(server):
    server.reply = _json(400, {"code": "Arrearage", "message": "…", "request_id": "r"})
    assert _fails("qwen_api").pause == "auth"


@BOTH
def test_error_page_that_is_not_json(server, platform):
    def reply(h):
        h.send_response(502)
        h.end_headers()
        h.wfile.write(b"<html>bad gateway</html>")
    server.reply = reply
    assert str(_fails(platform)) == "http_502"


@BOTH
def test_timeout(server, platform, monkeypatch):
    monkeypatch.setattr(api_engines, "DEADLINE_S", 0.3)
    server.reply = lambda h: time.sleep(1)
    assert str(_fails(platform)) == "timeout"


def test_keepalive_does_not_extend_deadline(server, monkeypatch):
    monkeypatch.setattr(api_engines, "DEADLINE_S", 0.3)

    def reply(h):
        h.send_response(200)
        h.end_headers()
        try:
            for _ in range(30):
                h.wfile.write(b"\n")
                time.sleep(0.1)
        except OSError:
            pass
    server.reply = reply
    t0 = time.monotonic()
    assert str(_fails("deepseek_api")) == "timeout"
    assert time.monotonic() - t0 < 2


@BOTH
def test_half_json(server, platform):
    server.reply = _json(200, OK[platform], cut=40)
    assert str(_fails(platform)) == "bad_json"


@BOTH
def test_connection_dropped(server, platform):
    def reply(h):
        h.send_response(200)
        h.send_header("Content-Length", "1000")
        h.end_headers()
        h.wfile.write(b'{"choices":')
    server.reply = reply
    assert str(_fails(platform)).startswith("network_")


@BOTH
@pytest.mark.parametrize("data", [{}, [], {"choices": []}, {"output": {"choices": [{}]}}, {"choices": [None]}])
def test_unexpected_shape(server, platform, data):
    server.reply = _json(200, data)
    assert str(_fails(platform)) == "bad_response"


@BOTH
@pytest.mark.parametrize("text", ["", "  \n", None])
def test_empty_answer(server, platform, text):
    server.reply = _json(200, _changed(platform, lambda c, d: c["message"].update(content=text)))
    assert str(_fails(platform)) == "empty_answer"


@BOTH
@pytest.mark.parametrize("reason", ["length", "content_filter", "aborted"])
def test_unfinished_answer_is_not_kept(server, platform, reason):
    server.reply = _json(200, _changed(platform, lambda c, d: c.update(finish_reason=reason)))
    err = _fails(platform)
    assert str(err) == f"unfinished_{reason}" and err.usage["output_tokens"] == 300  # 不能用，但也收费


def test_deepseek_error_with_http_200(server):
    server.reply = _json(200, {"error": {"message": "…", "code": "server_error"}, "usage": {}})
    assert str(_fails("deepseek_api")) == "http_200:server_error"


@BOTH
def test_missing_key_never_sends(server, platform, monkeypatch):
    monkeypatch.delenv(KEYS[platform])
    err = _fails(platform)
    assert (str(err), err.pause, server.seen) == ("no_api_key", "auth", [])


# ---- 后加的四家：照官方文档写的，样例按文档里的字段拼 ----
@FOUR
def test_new_engines_read_answer_sources_and_usage(server, platform):
    server.reply = _json(200, NEW[platform])
    a = api_engines.ask(platform, "眼线笔怎么选")
    assert a.text == "甲品牌的眼线笔可以看看[1]。" and a.cited_urls == ["https://a.example.com/1", "https://b.example.com/2"] and a.cited_urls_status == "ok"
    assert a.usage == {"input_tokens": 1200, "output_tokens": 300, "search_count": 1}
    auth, body = server.seen[0]
    assert auth == "Bearer test-key" and body["stream"] is False
    if platform == "kimi_api":
        assert body["input"] == "眼线笔怎么选" and body["include"] == ["web_search_call.action.sources"] and body["tools"] == [{"type": "web_search"}]
    else:
        assert body["messages"] == [{"role": "user", "content": "眼线笔怎么选"}] and body["thinking"] == {"type": "disabled"} and "tools" not in body
        assert body["web_search_options"] == {"doubao_api": {}, "hunyuan_api": {"enable": True}, "ernie_api": {"search_mode": "auto"}}[platform]


@FOUR
@pytest.mark.parametrize("data", [{}, [], {"choices": []}, {"choices": [None]}, {"output": [None], "status": "completed"}])
def test_new_engines_unexpected_shape(server, platform, data):
    server.reply = _json(200, data)
    assert str(_fails(platform)) == "bad_response"


@FOUR
def test_new_engines_cut_off_answer_is_not_kept(server, platform):
    data = json.loads(json.dumps(NEW[platform]))
    if platform == "kimi_api":
        data.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
    else:
        data["choices"][0]["finish_reason"] = "length"
    server.reply = _json(200, data)
    err = _fails(platform)
    assert str(err).startswith("unfinished_") and err.usage["output_tokens"] == 300


def test_searched_or_not_is_told_apart(server):
    """模型自己决定不搜，是没有来源；搜了却没给来源，是没拿到。文心强制搜索，没有就是没拿到。"""
    def status(platform, change):
        data = json.loads(json.dumps(NEW[platform]))
        change(data)
        server.reply = _json(200, data)
        return api_engines.ask(platform, "问").cited_urls_status

    def drop(d):
        d["choices"][0]["message"].pop("search_results")
    assert status("hunyuan_api", drop) == "unavailable"
    assert status("hunyuan_api", lambda d: (drop(d), d["usage"].pop("tool_usage"))) == "ok"
    assert status("ernie_api", drop) == "unavailable"
    assert status("kimi_api", lambda d: d["output"][0]["action"].pop("sources")) == "unavailable"
    assert status("kimi_api", lambda d: d["output"].pop(0)) == "ok"


def test_hunyuan_sources_in_the_other_place(server):
    data = json.loads(json.dumps(NEW["hunyuan_api"]))
    data["search_info"] = {"search_results": data["choices"][0]["message"].pop("search_results")}
    server.reply = _json(200, data)
    assert len(api_engines.ask("hunyuan_api", "问").cited_urls) == 2


def test_kimi_out_of_money_is_not_a_rate_limit(server):
    server.reply = _json(429, {"error": {"type": "exceeded_current_quota_error", "message": "…"}})
    assert _fails("kimi_api").pause == "auth"
    server.reply = _json(429, {"error": {"type": "rate_limit_reached_error", "message": "…"}})
    assert _fails("kimi_api").pause == "rate_limited"


# ---- 落库 ----
def test_saved_snapshot_is_on_its_own_channel(server):
    col("products").insert_one({"product_id": "p1", "name": "甲品牌"})
    server.reply = _json(200, _changed("qwen_api", lambda c, d: d["output"].pop("search_info")))
    q = {"question_id": "q1", "question_set_version": "formal", "product_id": "p1"}
    s = save_answer(q, api_engines.ask("qwen_api", "问"), "qwen_api", collect_round=1, repeat_idx=2, task_id="t1")
    assert (s["platform"], s["collect_path"], s["collect_method"]) == ("qwen_api", "official_api", "official_api")
    assert (s["repeat_idx"], s["mentions_brand"], s["cited_urls_status"]) == (2, True, "unavailable")
    assert s["model_or_product_version"] == api_engines.ENGINES["qwen_api"].model
    again = save_answer(q, api_engines.ask("qwen_api", "问"), "qwen_api", collect_round=1, repeat_idx=2, task_id="t1")
    assert again["_id"] == s["_id"] and col("eval_snapshots").count_documents({}) == 1  # 同一次提问只存一条


@pytest.mark.parametrize("platform", list(api_engines.ENGINES))
def test_missing_key_never_sends(platform, monkeypatch):
    monkeypatch.delenv(api_engines.ENGINES[platform].key_env, raising=False)
    monkeypatch.setattr(api_engines, "_post", lambda *a: pytest.fail("missing key"))
    with pytest.raises(CollectError, match="no_api_key"):
        api_engines.ask(platform, "护肤品怎么选？")


@pytest.mark.parametrize("count, expected", [(0, "not_searched"), (1, "searched"), (None, "unknown")])
def test_auto_search_signal_without_sources(server, count, expected):
    data = json.loads(json.dumps(QWEN_OK))
    data["output"].pop("search_info")
    data["usage"]["plugins"]["search"] = {} if count is None else {"count": count}
    server.reply = _json(200, data)
    answer = api_engines.ask("qwen_api", "问")
    assert answer.search_state == expected
    assert answer.cited_urls_status == ("ok" if count == 0 else "unavailable")


def test_forced_preview_does_not_mutate_native():
    assert api_engines.prepare_request("ernie_api", "问", mode="forced")["web_search_options"]["search_mode"] == "required"
    assert api_engines.prepare_request("ernie_api", "问")["web_search_options"]["search_mode"] == "auto"
