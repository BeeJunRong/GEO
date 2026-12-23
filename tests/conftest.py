"""测试共享：sys.path 注入 + mongomock 替换真实 Mongo（绝不连远程库）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

# 测试专用管理员：没有它登录类测试全部失败（CI 上没有 .env）。直接赋值，不用本机 .env 里的真账号，也不连真实模型。
os.environ.update({"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "test-admin-pw", "LLM_BASE_URL": "", "LLM_API_KEY": ""})
# 本机 .env 里的告警群、放宽过的模型名单和渠道账号的密钥也不能带进测试
os.environ.update({"ALERT_WEBHOOK_URL": "", "LLM_ALLOWED_HOSTS": "", "GEO_CHANNEL_SECRETS_FILE": ""})

import mongomock  # noqa: E402
import pytest  # noqa: E402

from backend.routers import auth as authmod  # noqa: E402
from geo.auth.sessions import ensure_admin  # noqa: E402
import geo.db as dbmod  # noqa: E402


def _use_fake_db() -> None:
    dbmod._client = mongomock.MongoClient()
    dbmod._db = dbmod._client["geo_test"]


@pytest.fixture(autouse=True)
def fake_db():
    _use_fake_db()
    authmod._fail_counts.clear()
    ensure_admin("admin", "pw-admin")
    yield
    authmod._fail_counts.clear()
    _use_fake_db()


@pytest.fixture(autouse=True)
def clear_login_rate_limits():
    from backend.routers import auth

    auth._fail_counts.clear()
    yield
    auth._fail_counts.clear()


@pytest.fixture(autouse=True)
def configure_test_admin():
    from geo.config import get_settings

    settings = get_settings()
    previous = settings.admin_username, settings.admin_password
    settings.admin_username = "admin"
    settings.admin_password = "test-admin-pw"
    yield
    settings.admin_username, settings.admin_password = previous
