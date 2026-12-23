"""模型地址允许名单：客户资料只能发给名单里的地址，默认只有本机和内网。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.config import get_settings
from geo.db import col
from geo.llm import client as llm

LOCAL = [
    "http://127.0.0.1:8011/v1", "http://localhost:11434/v1", "http://LOCALHOST:11434/v1", "http://[::1]:8000/v1",
    "http://10.1.2.3/v1", "http://172.16.0.1:8000/v1", "http://172.31.255.254/v1", "https://192.168.1.20/v1",
    "http://[fd00::1]:8000/v1", "http://host.docker.internal:11434/v1",
]
OUTSIDE = [
    "https://api.example.com/v1", "http://8.8.8.8/v1", "http://172.32.0.1/v1", "http://169.254.169.254/latest",
    "http://0.0.0.0:8000/v1", "http://[2001:db8::1]/v1", "http://[::ffff:8.8.8.8]/v1",
    # 看着像本机、其实不是的写法
    "http://127.0.0.1@api.example.com/v1", "http://127.0.0.1.example.com/v1", "http://localhost.example.com/v1",
    "http://2130706433/v1", "http://api.example.com#@127.0.0.1/",
]
MALFORMED = ["127.0.0.1:8011/v1", "http://xn--a/v1", "localhost:11434", "ftp://127.0.0.1/v1", "http://", "http://[bad/v1", "随便写的"]


@pytest.fixture()
def allow(monkeypatch):
    def use(value: str) -> None:
        monkeypatch.setattr(get_settings(), "llm_allowed_hosts", value)
    use("private")
    return use


@pytest.fixture()
def model_server():
    """假的模型服务。redirect_to 有值时把请求转到别处。"""
    started = []

    def start(redirect_to: str | None = None):
        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                self.server.hits.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if redirect_to:
                    self.send_response(307)
                    self.send_header("Location", redirect_to)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": '{"ok": true}'}}]}).encode())

            do_GET = do_POST = _answer

            def log_message(self, *args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        srv.hits, srv.base = [], f"http://127.0.0.1:{srv.server_port}/v1"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return srv
    yield start
    for srv in started:
        srv.shutdown()
        srv.server_close()


def _save(base_url: str) -> None:
    col("settings").update_one({"_id": "llm"}, {"$set": {"base_url": base_url, "model": "m", "api_key": "k"}},
                               upsert=True)


@pytest.mark.parametrize("url", LOCAL)
def test_local_addresses_allowed_by_default(allow, url):
    llm.check_base_url(url)


@pytest.mark.parametrize("url", OUTSIDE + MALFORMED)
def test_everything_else_refused_by_default(allow, url):
    with pytest.raises(llm.LLMError):
        llm.check_base_url(url)


def test_list_can_be_extended(allow):
    allow("private, LLM.example.com, 100.64.0.0/10, 203.0.113.7")
    for url in ("https://llm.example.com/v1", "http://100.92.1.1:8000/v1", "http://203.0.113.7/v1", LOCAL[0]):
        llm.check_base_url(url)
    for url in ("https://api.example.com/v1", "https://x.llm.example.com/v1", "http://203.0.113.8/v1"):
        with pytest.raises(llm.LLMError):
            llm.check_base_url(url)


def test_list_without_private_is_exact(allow):
    allow("192.168.1.20")
    llm.check_base_url("http://192.168.1.20:8000/v1")
    with pytest.raises(llm.LLMError):
        llm.check_base_url("http://127.0.0.1:8000/v1")


def test_empty_setting_means_default(monkeypatch):
    from geo.config import Settings
    monkeypatch.setenv("LLM_ALLOWED_HOSTS", "")
    assert Settings().llm_allowed_hosts == "private"


def test_message_names_the_host_and_the_setting(allow):
    with pytest.raises(llm.LLMError, match=r"api\.example\.com.*LLM_ALLOWED_HOSTS"):
        llm.check_base_url("https://user:secret@api.example.com/v1")


def test_calls_refuse_address_outside_list(allow, monkeypatch):
    """库里早就存着的旧地址，调用时也要拦。"""
    _save("https://api.example.com/v1")

    def no_network(*args, **kwargs):
        raise AssertionError("不该发出请求")
    monkeypatch.setattr(httpx, "Client", no_network)
    with pytest.raises(llm.LLMError, match="允许名单"):
        llm.complete_json("s", "u")
    with pytest.raises(llm.LLMError, match="允许名单"):
        list(llm.stream_chat("s", "u"))
    ok, msg = llm.probe()
    assert ok is False and "允许名单" in msg


def test_local_model_still_works(allow, model_server):
    srv = model_server()
    _save(srv.base)
    assert llm.complete_json("s", "u") == {"ok": True}
    assert llm.probe()[0] is True


def test_model_without_a_key_still_works(allow, model_server, monkeypatch):
    """本地模型常常不要密钥。密钥留空时不能发「Bearer 」加空白，httpx 会拒绝发送。"""
    monkeypatch.setattr(llm, "llm_conf", lambda: (srv.base, "m", ""))
    srv = model_server()
    assert llm.complete_json("s", "u") == {"ok": True}


@pytest.mark.parametrize("status, ours", [(401, 1), (402, 1), (403, 1), (404, 1), (429, 1), (503, 1), (400, 0)])
def test_refused_calls_count_as_service_failures(monkeypatch, status, ours):
    """密钥失效、欠费、模型名写错，每一条都会失败，是服务的问题，不能当成「查不到」照样出分。400 可能只是这条太长。"""
    monkeypatch.setattr(llm, "_client", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(status, text="no")), base_url="http://127.0.0.1/v1"))
    before = llm.service_failures()[0]
    with pytest.raises(llm.LLMError):
        llm.complete_json("s", "u")
    assert llm.service_failures()[0] - before == ours


@pytest.mark.parametrize("value, sent", [("", None), ("none", "none")])
def test_thinking_can_be_turned_off(allow, monkeypatch, value, sent):
    """默认不多传参数：有的模型服务见到不认识的参数会报错。"""
    monkeypatch.setattr(get_settings(), "llm_reasoning_effort", value)
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    monkeypatch.setattr(llm, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))
    llm.complete_json("s", "u")
    list(llm.stream_chat("s", "u"))
    assert [b.get("reasoning_effort") for b in bodies] == [sent, sent]
    assert [b["temperature"] for b in bodies] == [0.2, 0.2]  # 不指定时的温度


@pytest.mark.parametrize("env, status, sent", [("", 200, ["none"]), ("low", 200, ["none"]), ("", 400, ["none", None]), ("low", 400, ["none", "low"]), ("", 503, ["none"])])
def test_one_call_can_skip_thinking(allow, monkeypatch, env, status, sent):
    """只管这一次。服务不认这个设置、退回 400 的，按 .env 的设置再发一次；别的失败不重发。"""
    monkeypatch.setattr(get_settings(), "llm_reasoning_effort", env)
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content).get("reasoning_effort"))
        ok = status == 200 or status == 400 and bodies[-1] != "none"
        return httpx.Response(200 if ok else status, json={"choices": [{"message": {"content": "{}"}}]})
    monkeypatch.setattr(llm, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))
    if status == 503:
        with pytest.raises(llm.LLMError):
            llm.complete_json_at_once("s", "u", timeout=5)
    else:
        assert llm.complete_json_at_once("s", "u", timeout=5) == {}
    assert bodies == sent


def test_redirect_is_not_followed(allow, model_server):
    elsewhere = model_server()
    _save(model_server(redirect_to=elsewhere.base + "/chat/completions").base)
    with pytest.raises(llm.LLMError):
        llm.complete_json("s", "u")
    with pytest.raises(llm.LLMError):
        list(llm.stream_chat("s", "u"))
    assert llm.probe()[0] is False
    assert elsewhere.hits == []


def test_system_proxy_is_not_used(allow, model_server, monkeypatch):
    srv, proxy = model_server(), model_server()
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, proxy.base.removesuffix("/v1"))
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    _save(srv.base)
    llm.complete_json("s", "u")
    assert len(srv.hits) == 1 and proxy.hits == []


@pytest.fixture()
def admin(allow):
    with TestClient(app) as c:
        token = c.post("/api/auth/login", json={"username": "admin", "password": "test-admin-pw"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


def test_settings_page_refuses_outside_address(admin):
    r = admin.put("/api/settings/llm", json={"base_url": "https://api.example.com/v1", "model": "m"})
    assert r.status_code == 422 and "允许名单" in r.json()["detail"]
    assert col("settings").find_one({"_id": "llm"}) is None


def test_settings_page_saves_local_address(admin):
    r = admin.put("/api/settings/llm", json={"base_url": " http://192.168.1.20:8000/v1 "})
    assert r.status_code == 200 and r.json()["base_url"] == "http://192.168.1.20:8000/v1"
