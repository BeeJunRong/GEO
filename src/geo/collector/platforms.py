"""采集平台与通道的对照表。

一个平台代号只对应一个通道，所以按 platform 分开存、分开出数字，就不会把 API 和网页的结果混在一起。
"""
from __future__ import annotations

WEB = "c_web"
API = "official_api"  # 和 docs/02 的字段取值一致
CHANNELS = (WEB, API)
CHANNEL_LABELS = {WEB: "网页", API: "官方 API"}

# sources：存下来的来源是什么。cited 是回答引用的网页，searched 只是搜到的网页，不等于引用了（docs/27 §6.3）
PLATFORMS: dict[str, dict[str, str]] = {
    "doubao": {"name": "豆包", "collect_path": WEB, "sources": "cited"},
    "deepseek_api": {"name": "DeepSeek", "collect_path": API, "sources": "cited"},
    "qwen_api": {"name": "通义千问", "collect_path": API, "sources": "searched"},
}


def channel_of(platform: str) -> str:
    """平台所属通道；不认识的平台直接报错，避免数据进错通道。"""
    try:
        return PLATFORMS[platform]["collect_path"]
    except KeyError:
        raise ValueError(f"未知的采集平台：{platform}（可用：{'、'.join(PLATFORMS)}）") from None


def platform_label(platform: str) -> str:
    """界面和报表里的叫法，例如「DeepSeek（官方 API）」。"""
    p = PLATFORMS.get(platform)
    return f"{p['name']}（{CHANNEL_LABELS[p['collect_path']]}）" if p else platform
