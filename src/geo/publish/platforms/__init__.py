"""能发到哪些平台。加一个平台就在这个目录里加一个文件，写好 PLATFORMS，这里会自己找到。"""
from __future__ import annotations

import pkgutil
from importlib import import_module

from .base import Platform


def find_all() -> dict[str, Platform]:
    found: dict[str, Platform] = {}
    for m in pkgutil.iter_modules(__path__, f"{__name__}."):
        found |= {p.key: p for p in getattr(import_module(m.name), "PLATFORMS", [])}
    return found


PLATFORMS = find_all()
