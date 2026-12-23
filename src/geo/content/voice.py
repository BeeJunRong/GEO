"""品牌的说话方式：写稿时照着写，不让用的词写了就不合格。docs/31 §3.5。"""
from __future__ import annotations

from typing import Any

from ..db import col
from ..utils.soft_delete import audit, live

STYLE_MAX, WORD_MAX, WORDS_MAX = 300, 20, 50


def voice_of(product_id: str | None) -> dict[str, Any]:
    v = (col("products").find_one({"product_id": product_id}) or {}).get("voice") or {}
    return {"style": v.get("style") or "", "avoid": v.get("avoid") or []}


def save(product_id: str, style: str, avoid: list[str], user: dict[str, Any]) -> dict[str, Any]:
    words = list(dict.fromkeys(w for x in avoid if (w := x.strip())))
    if len(style.strip()) > STYLE_MAX:
        raise ValueError(f"说话的口气不要超过 {STYLE_MAX} 个字")
    if len(words) > WORDS_MAX or any(len(w) > WORD_MAX for w in words):
        raise ValueError(f"不让用的词最多 {WORDS_MAX} 个，每个不超过 {WORD_MAX} 个字")
    new, old = {"style": style.strip(), "avoid": words}, voice_of(product_id)
    col("products").update_one(live({"product_id": product_id}), {"$set": {"voice": new}})
    audit("voice_saved", actor=user, target=product_id, detail={"from": old, "to": new})
    return new
