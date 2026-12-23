"""官网部署（M4）：只有抽象和审核门，还没有真的能发到官网。docs/09 §3。

真实目标站点/凭据/方式待 M4-R1。没有给适配器时什么都不发，也不写投放登记。
只部署两人审核都通过的草稿；同一版已部署则跳过（幂等），改过又审过的新版会再部署。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..content.review import check_publishable, version_of
from ..db import col
from ..utils.soft_delete import live
from ..publish.records import DRYRUN, check_info, register_publish


class SiteAdapter(ABC):
    name = "site"

    @abstractmethod
    def push(self, draft: dict[str, Any]) -> str:
        """推送草稿到官网，返回发布 URL。"""


def deploy_draft(draft_id: str, adapter: SiteAdapter | None = None) -> dict[str, Any]:
    draft = col("content_drafts").find_one(live({"draft_id": draft_id}))
    if not draft:
        raise ValueError("草稿不存在或已删除")
    check_publishable(draft)  # 推送之前就要拦，不能等到登记
    rev = draft.get("rev") or 1
    if not adapter:
        return {"draft_id": draft_id, "rev": rev, "channel": DRYRUN, "published": False, "published_url": None}
    check_info(draft)
    # 只看官网自己的登记：发到别的平台不影响部署官网
    existing = col("publish_records").find_one({**version_of(draft_id, rev), "channel": adapter.name}, {"_id": 0})
    if existing:
        return {**existing, "published": True, "reused": True}  # 幂等：已部署跳过
    url = adapter.push(draft)
    return {**register_publish(draft_id, channel=adapter.name, published_url=url, owner="auto-deploy"), "published": True}
