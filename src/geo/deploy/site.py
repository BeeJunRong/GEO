"""官网部署（M4）：SiteAdapter 抽象 + DryRun 占位。docs/09 §3。

真实目标站点/凭据/方式待 M4-R1；未给前仅提供 DryRunSiteAdapter 以跑通流程与幂等。
只部署 status=approved 的草稿；同 draft_id 已部署则跳过（幂等）。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..db import col
from ..utils.soft_delete import live
from ..publish.records import register_publish
from ..content.review import ensure_publishable


class SiteAdapter(ABC):
    name = "site"

    @abstractmethod
    def push(self, draft: dict[str, Any]) -> str:
        """推送草稿到官网，返回发布 URL。"""


class DryRunSiteAdapter(SiteAdapter):
    """占位适配器：不真实推送，返回 dryrun URL（M4-R1 未定前的可验证实现）。"""
    name = "dryrun"

    def push(self, draft: dict[str, Any]) -> str:
        return f"dryrun://published/{draft['draft_id']}"


def deploy_draft(draft_id: str, adapter: SiteAdapter | None = None) -> dict[str, Any]:
    draft = col("content_drafts").find_one(live({"draft_id": draft_id}))
    if not draft:
        raise ValueError(f"draft not found: {draft_id}")
    # Check before calling the adapter: a rejected/one-review draft must not cause side effects.
    ensure_publishable(draft)
    existing = col("publish_records").find_one(live({"draft_id": draft_id}))
    if existing:
        return existing  # 幂等：已部署跳过
    adapter = adapter or DryRunSiteAdapter()
    url = adapter.push(draft)
    return register_publish(draft_id, channel=adapter.name, published_url=url, owner="auto-deploy")