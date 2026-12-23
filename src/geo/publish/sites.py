"""网站资料表：哪些网站能发、怎么发，由人维护，所有品牌共用。docs/02 §6.1。"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from pymongo.errors import DuplicateKeyError

from ..db import col
from ..report.sources import main_site
from ..utils.soft_delete import audit, now

SEED = Path(__file__).with_name("site_profiles.json")
PUBLISH = ("yes", "limited", "no", "unknown")  # 能发、有条件、不能发、没查过
FORMATS = ("qa", "compare", "product", "social")  # 问答、选购对比、产品资料、图文或口播
FIELDS = ("name", "domains", "publish", "how", "formats", "ad_label", "rule_url", "rule_checked_on", "owner")


class SiteTaken(ValueError):
    """这个域名已经登记在别的网站下。"""


def load() -> list[dict[str, Any]]:
    """全部网站资料。仓库里的初始内容，库里没有的先补进去；库里有的一律以库为准，不覆盖。"""
    have = list(col("site_profiles").find())
    ids, taken = {p["_id"] for p in have}, {d for p in have for d in p["domains"]}
    new = [s for s in json.loads(SEED.read_text(encoding="utf-8"))
           if s["site_id"] not in ids and not taken & set(s["domains"])]
    if new:
        col("site_profiles").create_index("domains", unique=True)
        for s in new:
            try:
                col("site_profiles").insert_one({"_id": s["site_id"], **{k: s[k] for k in FIELDS},
                                                 "updated_by": None, "updated_at": None})
            except DuplicateKeyError:
                pass  # 别人同时打开页面，已经导入了
        have = list(col("site_profiles").find())
    return [{"site_id": p.pop("_id"), **p} for p in have]


def finder(profiles: list[dict[str, Any]]) -> Callable[[str], str | None]:
    """返回一个函数：网址 -> 登记过的网站编号，按最长后缀找；没登记过的返回域名，不算来源的返回 None。"""
    owner = {d: p["site_id"] for p in profiles for d in p["domains"]}

    def find(url: str) -> str | None:
        host = main_site(url)
        parts = (host or "").split(".")
        return next((owner[d] for i in range(len(parts)) if (d := ".".join(parts[i:])) in owner), host)
    return find


def clean_domain(raw: str) -> str:
    """粘进来的可能是整个网址，只留域名。"""
    raw = raw.strip()
    host = main_site(raw if "://" in raw else f"https://{raw}")
    if not host or not re.fullmatch(r"[\w-]+(\.[\w-]+)+", host):
        raise ValueError(f"「{raw}」不能当域名登记，要写成 zhihu.com 这样")
    return host


def _clean(form: dict[str, Any]) -> dict[str, Any]:
    out = {k: v.strip() if isinstance(v, str) else v for k, v in form.items()}
    if not out["name"]:
        raise ValueError("请填网站名")
    out["domains"] = list(dict.fromkeys(clean_domain(d) for d in out["domains"] if d.strip()))
    if not out["domains"]:
        raise ValueError("请至少填一个域名")
    if out["rule_url"] and not (re.match("https?://", out["rule_url"], re.I) and urlsplit(out["rule_url"]).hostname):
        raise ValueError("规则出处要写 http 或 https 开头的完整网址")
    return out


def save(form: dict[str, Any], user: dict[str, Any], site_id: str | None = None) -> dict[str, Any] | None:
    """新增或修改一个网站，记审计。要改的网站不存在时返回 None；没有改动就不算改过。"""
    form = _clean(form)
    current = {p["site_id"]: p for p in load()}
    old = current.get(site_id) if site_id else None
    if site_id and not old:
        return None
    for p in current.values():
        if p["site_id"] != site_id and (same := [d for d in form["domains"] if d in p["domains"]]):
            raise SiteTaken(f"{'、'.join(same)} 已经登记在「{p['name']}」下，请直接改那一条")
    changed = [k for k in FIELDS if not old or old[k] != form[k]]
    if not changed:
        return old
    new_id = site_id or f"s-{uuid.uuid4().hex[:8]}"
    doc = {**form, "updated_by": user["username"], "updated_at": now()}
    try:
        col("site_profiles").update_one({"_id": new_id}, {"$set": doc}, upsert=not old)
    except DuplicateKeyError:
        raise SiteTaken("这个域名刚被别人登记了，请刷新后再改") from None
    audit("site_profile_changed" if old else "site_profile_added", actor=user, target=new_id,
          detail={"name": form["name"], **({"before": {k: old[k] for k in changed}} if old else {}), "after": {k: form[k] for k in changed}})
    return {"site_id": new_id, **doc}
