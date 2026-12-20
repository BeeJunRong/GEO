"""依赖注入 + src 路径引导。后端复用 src/geo，不重写评测逻辑。"""
from __future__ import annotations

import sys
from pathlib import Path

# 引导 src 到 path（backend/ 与 src/ 同级）
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from geo.config import get_settings  # noqa: E402
from geo.db import get_db, ping  # noqa: E402


def db():
    return get_db()


def settings():
    return get_settings()


def health() -> dict:
    return {"mongo": ping()}