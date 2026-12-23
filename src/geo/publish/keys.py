"""渠道账号的密钥：在服务器上单独的 JSON 文件里，不进数据库（docs/10 §2）。

文件里的名字就是账号编号。出错时只说哪里不对，不能带出文件里的内容。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..config import get_settings
from .platforms import PLATFORMS


class KeysError(ValueError):
    """密钥现在用不了。"""


def _read() -> dict[str, Any]:
    path = get_settings().channel_secrets_file
    if not path or not Path(path).is_file():  # 没配置时，容器里是 /dev/null
        raise KeysError("密钥没填：服务器上还没有密钥文件")
    if os.name == "posix" and os.stat(path).st_mode & 0o077:
        raise KeysError("密钥文件别人也能读，没有用它。先把权限改成 600")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 报错里会带着文件内容，不能往外抛
        data = None
    if not isinstance(data, dict):
        raise KeysError("密钥文件读不出来，请检查是不是正确的 JSON")
    return data


def keys_of(account: dict[str, Any]) -> dict[str, str]:
    """这个账号的密钥。每次现读，返回的是单独一份。"""
    fields = PLATFORMS[account["platform"]].key_fields
    mine = _read().get(account["account_id"])
    if not isinstance(mine, dict) or not all(isinstance(mine.get(k), str) and mine[k].strip() for k in fields):
        raise KeysError(f"密钥没填：在密钥文件里加上 {account['account_id']}，要有 {'、'.join(fields)}")
    return {k: mine[k].strip() for k in fields}


def filled(account: dict[str, Any]) -> bool:
    try:
        return bool(keys_of(account))
    except KeysError:
        return False


def hide(text: str, keys: dict[str, str]) -> str:
    """平台的报错可能带着密钥，存下来之前遮住。"""
    for value in keys.values():
        text = text.replace(value, "***")
    return text[:300]
