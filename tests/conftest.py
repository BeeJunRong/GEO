"""测试共享：sys.path 注入 + mongomock 替换真实 Mongo（绝不连远程库）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import mongomock  # noqa: E402
import pytest  # noqa: E402

import geo.db as dbmod  # noqa: E402


def _use_fake_db() -> None:
    dbmod._client = mongomock.MongoClient()
    dbmod._db = dbmod._client["geo_test"]


@pytest.fixture(autouse=True)
def fake_db():
    _use_fake_db()
    yield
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
