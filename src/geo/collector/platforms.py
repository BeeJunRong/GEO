"""采集平台与通道的对照表。

一个平台代号只对应一个通道，所以按 platform 分开存、分开出数字，就不会把 API 和网页的结果混在一起。
"""
from __future__ import annotations

from typing import Any

WEB = "c_web"
API = "official_api"  # 和 docs/02 的字段取值一致
CHANNELS = (WEB, API)
DEFAULT_REPEATS = 3  # 每题固定问几次（1.1 定稿）。采不到的不自动补，按拿到的回答统计
CHANNEL_LABELS = {WEB: "网页", API: "官方 API"}

# sources：存下来的来源是什么。cited 是回答引用的网页，searched 只是搜到的网页，不等于引用了（docs/27 §6.3）
# manual：没有自动采集，只能由人问完再录进来（docs/27 §8）
PLATFORMS: dict[str, dict[str, Any]] = {
    "doubao": {"name": "豆包", "collect_path": WEB, "sources": "cited"},
    "deepseek_api": {"name": "DeepSeek", "collect_path": API, "sources": "cited"},
    "qwen_api": {"name": "通义千问", "collect_path": API, "sources": "searched"},
    # 下面四家的接口照官方文档写好了，还没有密钥、没有真实调用过。没测过就不在各页面上占位置
    "doubao_api": {"name": "豆包", "collect_path": API, "sources": "cited", "quiet": True},
    "kimi_api": {"name": "Kimi", "collect_path": API, "sources": "searched", "quiet": True},
    "hunyuan_api": {"name": "腾讯混元", "collect_path": API, "sources": "searched", "quiet": True},
    "ernie_api": {"name": "文心一言", "collect_path": API, "sources": "searched", "quiet": True},
    "deepseek_web": {"name": "DeepSeek", "collect_path": WEB, "sources": "cited", "manual": True},
    "qwen_web": {"name": "通义千问", "collect_path": WEB, "sources": "searched", "manual": True},
    # 下面三家页面上列出的网页是不是正文引用的，还没有在真页面上核对过，先按「搜到」记，不说成引用
    "wenxin_web": {"name": "文心一言", "collect_path": WEB, "sources": "searched", "manual": True},
    "yuanbao_web": {"name": "元宝", "collect_path": WEB, "sources": "searched", "manual": True},
    "kimi_web": {"name": "Kimi", "collect_path": WEB, "sources": "searched", "manual": True},
}
AUTO = tuple(p for p, x in PLATFORMS.items() if not x.get("manual"))  # 能自动采集的
BY_HAND = tuple(p for p, x in PLATFORMS.items() if x["collect_path"] == WEB)  # 能手动导入的：人只能在网页上问


def hide_when_empty(platform: str) -> bool:
    """没有数据时，各页面要不要把它列出来写「还没测过」。"""
    return bool(PLATFORMS[platform].get("manual") or PLATFORMS[platform].get("quiet"))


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
