"""配置加载：.env（密钥）+ config YAML（非敏感）。密钥不进代码。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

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


class Settings:
    """运行时配置。敏感项从环境变量读取，禁止硬编码。"""

    def __init__(self) -> None:
        _load_env()
        self.mongo_uri: str = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
        self.mongo_db: str = os.environ.get("MONGO_DB", "geo")
        self.llm_base_url: str = os.environ.get("LLM_BASE_URL", "")
        self.llm_api_key: str = os.environ.get("LLM_API_KEY", "")  # 仅环境变量注入
        self.llm_model: str = os.environ.get("LLM_MODEL", "")
        self.report_language: str = os.environ.get("REPORT_LANGUAGE", "zh")
        self.qa_mode: str = os.environ.get("GEO_QA_MODE", "extractive")  # extractive|generative（生成式需批准，第三处 LLM）
        self.admin_username: str = os.environ.get("ADMIN_USERNAME", "")
        self.admin_password: str = os.environ.get("ADMIN_PASSWORD", "")
        self.cors_origins: str = os.environ.get("CORS_ORIGINS", "http://localhost:5173")

    @classmethod
    def from_yaml(cls, path: str | Path | None = None) -> "Settings":
        s = cls()
        p = Path(path) if path else PROJECT_ROOT / "config" / "config.example.yaml"
        if yaml is not None and p.exists():
            data: dict[str, Any] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            # 非敏感默认值可由 YAML 提供；环境变量优先（密钥永不入 YAML）
            s.report_language = data.get("report", {}).get("language", s.report_language)
        return s


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_yaml()
    return _settings