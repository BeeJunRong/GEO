"""行业模板：一类生意通常会被问到的问题、不能写的词、要客户补的资料。docs/31 §6.3。

内容在 data/industries.yaml，是我们自己写的。套用时把「{品类}」「{品牌}」换成这个品牌的，加进备选库，由人挑过再定稿。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ..content import evidence, voice
from ..db import col
from ..utils.product_match import product_name
from ..utils.soft_delete import audit, live
from .ai_gen import NoCategory, batch_add
from .rules import LAYERS, alike, category_names

FILE = Path(__file__).resolve().parents[3] / "data" / "industries.yaml"


@lru_cache
def _all() -> list[dict[str, Any]]:
    return yaml.safe_load(FILE.read_text(encoding="utf-8"))["industries"]


def listing() -> list[dict[str, str]]:
    return [{"key": t["key"], "name": t["name"], "example": t["example"]} for t in _all()]


def preview(product_id: str, key: str) -> dict[str, Any]:
    """换好词的样子。已经有差不多的问题，标出来，默认不选。"""
    t = next((t for t in _all() if t["key"] == key), None)
    if not t:
        raise KeyError(key)
    brand = product_name(product_id)
    words = category_names((col("products").find_one(live({"product_id": product_id})) or {}).get("category"))
    if not words:
        raise NoCategory("这个品牌还没有填品类，问题里写不出问的是什么。先到「品牌资料 › 品牌」填上")
    have = [q["text"] for q in col("questions").find(live({"product_id": product_id}), {"text": 1})]
    avoid = voice.voice_of(product_id)["avoid"]
    questions = [{"text": text, "layer": layer, "layer_name": LAYERS[layer][0], "have": any(alike(text, h) for h in have)}
                 for layer, rows in t["questions"].items() for row in rows for text in [row.replace("{品类}", words[0]).replace("{品牌}", brand)]]
    return {"key": key, "name": t["name"], "questions": questions, "avoid": [{"text": w, "have": w in avoid} for w in t["avoid"]], "asks": t["asks"], "note": t.get("note", "")}


def apply(product_id: str, key: str, texts: list[str], *, avoid: bool, asks: bool, user: dict[str, Any]) -> dict[str, Any]:
    """只加模板里有的、人勾了的。"""
    t = preview(product_id, key)
    layers = {q["text"]: q["layer"] for q in t["questions"]}
    res = batch_add(items=[x for x in texts if x in layers], product_id=product_id, layers=layers, source="template", group=t["name"])
    words = asked = 0
    if avoid:
        now = voice.voice_of(product_id)
        new = [w["text"] for w in t["avoid"] if not w["have"]]
        if new:
            voice.save(product_id, now["style"], [*now["avoid"], *new], user)
        words = len(new)
    if asks:
        for need in t["asks"]:
            evidence.add(product_id, product_name(product_id), need, f"{t['name']}这一行常被问到", source="checklist", gap={})
        asked = len(t["asks"])
    out = {"added": res["added"], "skipped": res["skipped"], "avoid": words, "asks": asked}
    audit("template_used", actor=user, target=product_id, detail={"template": key, **out})
    return out
