"""事实的三元组：按原文自动拆成「主体—属性—值」，人可以改、可以补，也可以填有效期（docs/06）。

没人改过的（没有 triples_edited）每次都按原文重拆；人改过的留着，原文再改时标 triples_stale，重看之前不参与判断。
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from ..db import col
from ..scoring.claims import Triple, parse_triples, read_quantity, to_day
from ..scoring.quantities import normalize, quantities
from ..utils.soft_delete import live, now

SOON = timedelta(days=30)
_NUMBER = re.compile(r"(?:价格|原价|活动价|优惠|运费|容量|重量|功率|尺寸|直径|厚度|交期|保质期|质保期|退货期|时间|时长|含量|年份|数)$")


def today() -> date:
    return to_day(now())


def split(fact: dict[str, Any]) -> list[dict[str, Any]]:
    """按原文拆。没读懂的分句也留着（主体是空的），判断时靠它们避免误判。"""
    entity = str(fact.get("entity") or "")
    return [_row(t, entity) for t in parse_triples(str(fact.get("fact") or ""), entity)]


def _row(t: Triple, entity: str) -> dict[str, Any]:
    name = normalize(entity)
    subject = entity + t.subject[len(name):] if name and t.subject.startswith(name) else t.subject  # 品牌名保留原来的大小写
    unit = "" if t.quantity and not t.value[-1].isdigit() else t.unit  # 「199-259 元」的值里已经带着单位
    return {"subject": subject, "attribute": t.attribute, "value": t.value, "unit": unit, "polarity": t.polarity,
            "valid_from": t.valid_from or None, "valid_to": None, "scope": sorted(t.scope), "rest": t.rest}


def fill(product_id: str) -> None:
    """已确认、没人改过三元组的事实，按原文补上或重拆。"""
    for f in col("brand_facts").find(live({"product_id": product_id, "confirmed": {"$ne": False}, "triples_edited": None})):
        if f.get("triples") != (rows := split(f)):  # 拆的时候可能正好有人在改，改过的不覆盖
            col("brand_facts").update_one({"_id": f["_id"], "fact": f["fact"], "triples_edited": None}, {"$set": {"triples": rows}})


def check(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """检查人填的三元组，写法统一后返回；填错了说明是第几条、怎么改。"""
    out, i = [], 0
    for r in rows:
        t = {k: str(r.get(k) or "").strip() for k in ("subject", "attribute", "value", "unit", "rest")}
        i += bool(t["subject"] or t["attribute"] != "描述")  # 没读懂的分句在页面上不占行
        t["polarity"] = r.get("polarity") or "+"
        if not t["attribute"] or not t["value"] or not t["subject"] and t["attribute"] != "描述":
            raise ValueError(f"第 {i} 条：说的是谁、哪方面、是什么，都要填")
        if t["polarity"] not in ("+", "-"):
            raise ValueError(f"第 {i} 条：只能选「是」或「不是」")
        if _NUMBER.search(t["attribute"]) and not read_quantity(t["attribute"], t["value"], t["unit"]):
            raise ValueError(f"第 {i} 条：「{t['attribute']}」要写清数字和单位，例如 299 元、50ml")
        for k in ("valid_from", "valid_to"):
            try:
                t[k] = date.fromisoformat(str(r[k])).isoformat() if r.get(k) else None
            except ValueError:
                raise ValueError(f"第 {i} 条：日期要写成 2026-06-01 这样") from None
        if t["valid_from"] and t["valid_to"] and t["valid_from"] > t["valid_to"]:
            raise ValueError(f"第 {i} 条：开始日期不能晚于结束日期")
        t["scope"] = sorted({_term(s) for s in r.get("scope") or [] if s.strip()})
        out.append(t)
    return out


def _term(text: str) -> str:
    """限定条件的写法和自动拆出来的一致：「50 毫升」记成 50ml。"""
    s = normalize(text)
    q = next((q for q in quantities(s) if q.text == s and q.lo == q.hi), None)
    return f"{q.lo:g}{q.unit}" if q else s


def in_force(fact: dict[str, Any], day: date | None = None) -> bool:
    """这一天能不能用整条原文：里面每一项都在有效期内才行。原文改过、要点还没重看的，先按旧的日期算。"""
    on = (day or today()).isoformat()
    return all((t.get("valid_from") or "") <= on <= (t.get("valid_to") or "9999") for t in fact.get("triples") or [])


def due(fact: dict[str, Any]) -> list[dict[str, Any]]:
    """已经过期的，和 30 天内到期的。"""
    on, soon = today().isoformat(), (today() + SOON).isoformat()
    return [{**{k: t.get(k) for k in ("subject", "attribute", "value", "unit", "valid_to")}, "expired": t["valid_to"] < on}
            for t in fact.get("triples") or [] if t.get("valid_to") and t["valid_to"] <= soon]
