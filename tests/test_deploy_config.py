"""部署文件里容易改坏、改坏了又不容易发现的几条，加上健康检查。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pymongo.uri_parser import parse_uri

import backend.deps as deps
from backend.app import app
from geo.config import Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def services() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]


def test_only_web_is_published_and_only_locally(services):
    assert [n for n, s in services.items() if "ports" in s] == ["web"]
    assert all(p.startswith("${GEO_BIND:-127.0.0.1}:") for p in services["web"]["ports"])
    assert [n for n, s in services.items() if s.get("network_mode") == "host"] == ["model-proxy"]


def test_model_proxy_does_not_listen_on_the_network(services):
    """转接的是没有密码的模型，只能让本机的容器用。"""
    assert services["model-proxy"]["environment"]["PROXY_LISTEN"] == "${MODEL_PROXY_LISTEN:-172.17.0.1:18012}"


def test_compose_needs_a_mongo_password(services):
    assert services["mongo"]["environment"]["MONGO_INITDB_ROOT_PASSWORD"].startswith("${MONGO_PASSWORD:?")


def test_optional_services_are_off_by_default(services):
    assert {n: s["profiles"] for n, s in services.items() if "profiles" in s} == {
        "worker": ["worker"], "model-proxy": ["model-proxy"]}


def test_channel_keys_are_mounted_read_only_and_optional(services):
    """渠道账号的密钥只能读；没配置时挂一个空的，照样能启动。"""
    for name in ("backend", "worker"):
        [mount] = [v for v in services[name]["volumes"] if "GEO_CHANNEL_SECRETS_FILE" in v]
        inside = services[name]["environment"]["GEO_CHANNEL_SECRETS_FILE"]
        assert mount == "${GEO_CHANNEL_SECRETS_FILE:-/dev/null}:" + inside + ":ro"
    assert re.search(r"^GEO_CHANNEL_SECRETS_FILE=$", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M)
    assert "/channel_secrets*.json" in (ROOT / ".gitignore").read_text(encoding="utf-8").split()


def test_images_do_not_carry_secrets_or_customer_files():
    """构建时只放进点名的目录，.env、截图、报表、备份都进不了镜像。"""
    rules = (ROOT / "backend" / "Dockerfile.dockerignore").read_text(encoding="utf-8").split()
    assert rules[0] == "*"
    allowed = {r[1:].split("/")[0] for r in rules if r.startswith("!")}
    assert allowed == {"requirements.txt", "src", "backend", "tools", "scripts", "config", "data", "tests"}
    assert "!tests/data" in rules and "!tests" not in rules  # 只要考试用的虚构题


def test_example_env_has_no_usable_password():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^MONGO_PASSWORD=$", text, re.M)
    assert re.search(r"^ALERT_WEBHOOK_URL=$", text, re.M)


def _settings(monkeypatch, **env) -> Settings:
    for name in ("MONGO_URI", "MONGO_HOST", "MONGO_USER", "MONGO_PASSWORD"):
        monkeypatch.setenv(name, env.get(name, ""))
    return Settings()


def test_mongo_uri_built_from_parts(monkeypatch):
    s = _settings(monkeypatch, MONGO_HOST="mongo", MONGO_USER="geo", MONGO_PASSWORD="p@ss:/w%rd")
    parsed = parse_uri(s.mongo_uri)
    assert (parsed["username"], parsed["password"]) == ("geo", "p@ss:/w%rd")
    assert parsed["nodelist"] == [("mongo", 27017)]
    assert parsed["options"]["authSource"] == "admin"


def test_mongo_uri_setting_wins_and_default_stays(monkeypatch):
    assert _settings(monkeypatch, MONGO_URI="mongodb://db:1", MONGO_HOST="mongo").mongo_uri == "mongodb://db:1"
    assert _settings(monkeypatch).mongo_uri == "mongodb://127.0.0.1:27017"


def test_health_fails_when_database_is_down(monkeypatch):
    c = TestClient(app)
    monkeypatch.setattr(deps, "ping", lambda: True)
    r = c.get("/api/health")
    assert r.status_code == 200 and r.json()["mongo"] is True
    monkeypatch.setattr(deps, "ping", lambda: False)
    r = c.get("/api/health")
    assert r.status_code == 503 and r.json()["mongo"] is False


def test_pdf_falls_back_when_browser_is_missing(monkeypatch, tmp_path):
    """服务器镜像里没有浏览器：不生成 PDF，但网页版报表照常。"""
    from geo.report.generator import html_to_pdf
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "no-browser"))
    page = tmp_path / "r.html"
    page.write_text("<p>报表</p>", encoding="utf-8")
    path, note = html_to_pdf(page, tmp_path / "r.pdf")
    assert path is None and note


def test_static_files_are_compressed_behind_another_proxy():
    """公网测试站前面还有一层 nginx，用 HTTP/1.0 来取。默认不给它压，主程序要多传两倍。"""
    conf = (ROOT / "frontend/nginx.conf").read_text(encoding="utf-8")
    assert "gzip_http_version 1.0;" in conf and "gzip_proxied any;" in conf
