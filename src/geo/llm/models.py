"""用哪几个模型：一个主的，最多三个备用的，和各自的单价（docs/28 §10）。存在 settings 集合的 llm 那一条里。

主模型填在原来的 base_url、model、api_key，没填的用 .env；备用的在 backups 里。密钥只给页面看头尾。
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from typing import Any

from ..db import col
from ..utils.soft_delete import audit
from . import client

MOST_BACKUPS = 3
KEYS = ("base_url", "model", "api_key")


def masked(key: str) -> str:
    return (key[:6] + "…" + key[-4:]) if len(key) > 12 else "*" * len(key)


def _saved() -> dict[str, Any]:
    return col("settings").find_one({"_id": "llm"}) or {}


def view() -> dict[str, Any]:
    d, main = _saved(), client.main_model()
    p = main["price"] or (None, None)
    return {"base_url": main["base"], "model": main["model"], "api_key_masked": masked(main["key"]), "api_key_set": bool(main["key"]),
            "price_in": p[0], "price_out": p[1], "month_cap": d.get("month_cap"), "most_backups": MOST_BACKUPS,
            "backups": [{**{k: b.get(k) for k in ("id", "base_url", "model", "price_in", "price_out")}, "api_key_masked": masked(b.get("api_key") or "")}
                        for b in d.get("backups") or []]}


def _amount(v: Any, what: str) -> float | None:
    if v is None:
        return None
    if not (math.isfinite(v) and v >= 0):
        raise ValueError(f"{what}要填 0 以上的数")
    return float(v)


def _price(one: dict[str, Any], who: str) -> dict[str, float | None]:
    p_in, p_out = _amount(one.get("price_in"), f"{who}的单价"), _amount(one.get("price_out"), f"{who}的单价")
    if (p_in is None) != (p_out is None):
        raise ValueError(f"{who}的两个单价要一起填，不知道就都空着")
    return {"price_in": p_in, "price_out": p_out}


def _backup(new: dict[str, Any], n: int, old: dict[str, dict[str, Any]]) -> dict[str, Any]:
    who, base, model = f"第 {n} 个备用模型", (new.get("base_url") or "").strip(), (new.get("model") or "").strip()
    if not base or not model:
        raise ValueError(f"{who}的地址和模型名都要填")
    client.check_base_url(base)
    was = old.get(new.get("id") or "") or {}
    # 换了地址就要重新填密钥，不能把原来那家的密钥发给新地址
    kept = was.get("api_key") or "" if was.get("base_url") == base else ""
    return {"id": was.get("id") or uuid.uuid4().hex[:8], "base_url": base, "model": model, "api_key": (new.get("api_key") or "").strip() or kept, **_price(new, who)}


def save(new: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    """new 里只有要改的几项。地址不在允许名单里抛 LLMError，填错了抛 ValueError。"""
    d, upd = _saved(), {k: v.strip() for k in KEYS if (v := new.get(k)) and v.strip()}
    if "base_url" in upd:
        client.check_base_url(upd["base_url"])
    base, model = (upd.get(k) or now for k, now in zip(KEYS[:2], client.llm_conf()))
    if "price_in" in new or "price_out" in new:
        upd |= _price(new, "主模型")
        upd["price_model"] = model  # 单价跟着模型走，换了模型不能还按原来的算
    if "month_cap" in new:
        upd["month_cap"] = _amount(new["month_cap"], "每月上限")
    if "backups" in new:
        if len(new["backups"]) > MOST_BACKUPS:
            raise ValueError(f"备用模型最多 {MOST_BACKUPS} 个")
        old = {b["id"]: b for b in d.get("backups") or []}
        upd["backups"] = [_backup(b, n, old) for n, b in enumerate(new["backups"], 1)]
    if not upd:
        raise ValueError("无可更新字段")
    after = {**d, **upd}
    if after.get("month_cap") is not None:
        priced = after.get("price_in") is not None and after.get("price_model") == model
        lack = [model] * bool(base and not priced and not client.is_local(base)) + [
            b["model"] for b in after.get("backups") or [] if b["price_in"] is None and not client.is_local(b["base_url"])]
        if lack:
            raise ValueError(f"设了每月上限，就要填单价，不然算不出花了多少：{'、'.join(lack)}")
    col("settings").update_one({"_id": "llm"}, {"$set": {**upd, "updated_at": datetime.now(timezone.utc)}}, upsert=True)
    audit("update_llm_settings", actor=user, target="llm", detail={"fields": list(upd)})
    return view()
