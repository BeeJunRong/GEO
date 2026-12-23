"""配置加载：.env（密钥）+ config YAML（非敏感）。密钥不进代码。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_env() -> None:
    if load_dotenv is not None:
        # 优先 .env，其次 .env.example 仅做占位参考（不覆盖真实值）
        env_path = PROJECT_ROOT / ".env"
        if env_path.exists():
            load_dotenv(env_path)


def _mongo_uri() -> str:
    """有 MONGO_URI 就用它；容器里没有，用 MONGO_HOST 等几项拼。密码要转义，否则带 @ 或 / 时连不上。"""
    if os.environ.get("MONGO_URI"):
        return os.environ["MONGO_URI"]
    host = os.environ.get("MONGO_HOST")
    if not host:
        return "mongodb://127.0.0.1:27017"
    login = ":".join(quote_plus(os.environ.get(k, "")) for k in ("MONGO_USER", "MONGO_PASSWORD"))
    return f"mongodb://{login}@{host}/?authSource=admin"


class Settings:
    """运行时配置。敏感项从环境变量读取，禁止硬编码。"""

    def __init__(self) -> None:
        _load_env()
        self.mongo_uri: str = _mongo_uri()
        self.mongo_db: str = os.environ.get("MONGO_DB", "geo")
        self.llm_base_url: str = os.environ.get("LLM_BASE_URL", "")
        self.llm_api_key: str = os.environ.get("LLM_API_KEY", "")  # 仅环境变量注入
        self.llm_model: str = os.environ.get("LLM_MODEL", "")
        self.llm_reasoning_effort: str = os.environ.get("LLM_REASONING_EFFORT", "")  # 不填就不传
        # 允许发请求的模型地址；private 表示本机和内网（docs/28）
        self.llm_allowed_hosts: str = os.environ.get("LLM_ALLOWED_HOSTS") or "private"
        self.report_language: str = os.environ.get("REPORT_LANGUAGE", "zh")
        self.qa_mode: str = os.environ.get("GEO_QA_MODE", "extractive")  # extractive|generative（生成式需批准，第三处 LLM）
        self.admin_username: str = os.environ.get("ADMIN_USERNAME", "")
        self.admin_password: str = os.environ.get("ADMIN_PASSWORD", "")
        self.cors_origins: str = os.environ.get("CORS_ORIGINS", "http://localhost:5173")
        self.alert_webhook_url: str = os.environ.get("ALERT_WEBHOOK_URL", "")  # 地址里带密钥，不能写进日志
        self.alert_state_dir: str = (os.environ.get("GEO_ALERT_STATE_DIR")
                                     or str(PROJECT_ROOT / "artifacts" / "alerts"))
        # 渠道账号的密钥文件（docs/10 §2）。这里只有路径，内容由 publish/keys.py 用到时才读
        self.channel_secrets_file: str = os.environ.get("GEO_CHANNEL_SECRETS_FILE", "")
        self.version: str = os.environ.get("GEO_VERSION", "")  # 发版时写入，健康检查用它确认新版在运行

    @classmethod
    def from_yaml(cls, path: str | Path | None = None) -> "Settings":
        s = cls()
        p = Path(path) if path else PROJECT_ROOT / "config" / "config.example.yaml"
        if yaml is not None and p.exists():
            data: dict[str, Any] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            # 非敏感默认值可由 YAML 提供；环境变量优先（密钥永不入 YAML）
            if not os.environ.get("REPORT_LANGUAGE"):
                s.report_language = data.get("report", {}).get("language", "zh")
        return s


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_yaml()
    return _settings