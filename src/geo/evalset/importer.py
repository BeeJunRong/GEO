"""把已有的回答抽一部分做成评测题。只留约定字段，厂商的编号和判断一律不带进来。"""
from __future__ import annotations

import hashlib
import json
import random
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..db import col
from ..facts.versions import list_versions
from ..scoring.claims import to_day
from ..utils.product_match import brand_config, find_mentions, product_name
from ..utils.soft_delete import live

CHANNELS = ("official_api", "c_web", "desktop", "synthetic")
SPLITS = ("practice", "sealed")
FIELDS = ("question", "answer", "engine", "channel", "date", "model", "mentioned")
OPTIONAL = ("date", "model")  # 没有就记「未知」
_YES, _NO = {"true", "1", "是", "yes"}, {"false", "0", "否", "no"}
_DATE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:(?:T|\s+)(\d{1,2})(:.*))?")


def _flag(value: Any) -> bool:
    text = str(value).strip().lower()
    if text in _YES or text in _NO:
        return text in _YES
    raise ValueError("看不懂「是否提到品牌」这一项，只能是 是/否、true/false、1/0")


def _date(value: Any) -> str:
    """统一写成 2026-12-05。没有日期是「未知」；写了却认不出的要报错，不然考试会悄悄改用事实版本的日期。"""
    text = "" if value is None else str(value).strip()
    if text in ("", "未知"):
        return "未知"
    m = _DATE.fullmatch(text)
    day = to_day(f"{m[1]}-{m[2]:0>2}-{m[3]:0>2}" + (f"T{m[4]:0>2}{m[5]}" if m[4] else "")) if m else None
    if not day:
        raise ValueError(f"看不懂日期「{text[:25]}」，请写成 2026-12-05、2026/12/5 或 2026年12月5日")
    return day.isoformat()


def read_rows(path: str | Path, mapping: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """读 JSONL。mapping：我们的字段名 → 文件里的字段名；values 里可以再写取值怎么换，例如通道的叫法。"""
    mapping = mapping or {}
    values = mapping.get("values") or {}
    rows = []
    for no, line in enumerate(Path(path).read_text(encoding="utf-8-sig").split("\n"), 1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
            row = {}
            for f in FIELDS:
                v = raw.get(mapping.get(f, f))
                if v is None and f not in OPTIONAL:
                    raise ValueError(f"缺少「{mapping.get(f, f)}」")
                row[f] = values.get(f, {}).get(str(v), v)
            row["mentioned"], row["date"] = _flag(row["mentioned"]), _date(row["date"])
        except (ValueError, AttributeError) as exc:
            what = "不是完整的 JSON" if isinstance(exc, json.JSONDecodeError) else exc
            raise ValueError(f"第 {no} 行：{what}") from exc
        rows.append(row)
    return rows


def _hash(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode()).hexdigest()[:12]


def _group(question: str) -> str:
    """同一个问题的编号。空格、标点、全角半角不同，仍算同一个问题，否则会分到两份里去。"""
    text = unicodedata.normalize("NFKC", question).lower()
    return "q-" + _hash("".join(ch for ch in text if ch.isalnum()) or question)


def _quota(have: dict[str, tuple[int, int]], per_engine: int, mentioned: int) -> dict[str, int]:
    """每个引擎抽几条「提到」的：尽量平均，不够的由别的引擎补。"""
    short = [f"{e}（{y + n} 条）" for e, (y, n) in sorted(have.items()) if y + n < per_engine]
    if short:
        raise ValueError(f"这些引擎的回答不够 {per_engine} 条：{'、'.join(short)}")
    low = {e: max(0, per_engine - n) for e, (_, n) in have.items()}
    high = {e: min(per_engine, y) for e, (y, _) in have.items()}
    if not sum(low.values()) <= mentioned <= sum(high.values()):
        raise ValueError(f"凑不出 {mentioned} 条提到品牌的：按每个引擎 {per_engine} 条，"
                         f"只能在 {sum(low.values())} 到 {sum(high.values())} 之间")
    quota = low
    while sum(quota.values()) < mentioned:
        e = min((e for e in quota if quota[e] < high[e]), key=lambda e: (quota[e], e))
        quota[e] += 1
    return quota


def _split(groups: dict[str, list[bool]], fixed: dict[str, str], load: dict[str, list[int]]) -> dict[str, str]:
    """按问题分两份，提到品牌的条数和总条数都尽量各一半。以前分过的问题保持原样。

    load 是库里两份各有 [提到品牌的, 全部] 几条，新问题先补少的那份。
    """
    out = {g: fixed[g] for g in groups if g in fixed}
    # 大的先分，剩下的小问题正好用来找平
    for g in sorted(groups, key=lambda g: (g not in fixed, -sum(groups[g]), -len(groups[g]))):
        hits = sum(groups[g])
        s = out.setdefault(g, min(SPLITS, key=lambda s: (load[s][0] if hits else 0, load[s][1])))
        load[s][0] += hits
        load[s][1] += len(groups[g])
    return out


def import_answers(rows: list[dict[str, Any]], product_id: str, per_engine: int = 20, mentioned: int = 70,
                   *, seed: int) -> list[dict[str, Any]]:
    """抽题并分成练习份和封存份，返回 K1 格式的题目，不写库。凑不够数就报错，不悄悄少抽。"""
    brand = product_name(product_id)
    match = col("products").find_one(live({"product_id": product_id})).get("match") or {}
    version = next(iter(list_versions(product_id)), None)
    bad = sorted({str(r["channel"]) for r in rows} - set(CHANNELS))
    if bad:
        raise ValueError(f"不认识的通道：{'、'.join(bad)}（可用：{'、'.join(CHANNELS)}）")

    pool: dict[str, tuple[dict[str, Any], bool]] = {}  # 一字不差的重复回答，题号相同，只留一条
    for r in rows:
        question, answer = str(r["question"]).strip(), str(r["answer"])
        if not question or not answer.strip():
            continue
        item = {"item_id": "real-" + _hash(product_id, str(r["engine"]), r["channel"], question, answer),
                "source": "real", "split": None, "group": _group(question), "case_type": None,
                "question": question, "answer": answer, "engine": str(r["engine"]), "channel": r["channel"],
                "date": str(r.get("date") or "未知"), "model": str(r.get("model") or "未知"), "brand": brand,
                "brand_match": {"names": match.get("names") or [brand], "aliases": match.get("aliases") or [],
                                "exclude": match.get("exclude") or []},
                "product_id": product_id, "facts_version": version and version["version_id"]}
        pool[item["item_id"]] = (item, bool(r["mentioned"]))

    by_engine: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
    for _, (item, hit) in sorted(pool.items()):  # 按题号排好再抽，结果就和文件里的先后无关
        by_engine[item["engine"]][0 if hit else 1].append(item)
    quota = _quota({e: (len(y), len(n)) for e, (y, n) in by_engine.items()}, per_engine, mentioned)

    rng = random.Random(seed)
    items = []
    for e in sorted(by_engine):
        yes, no = by_engine[e]
        items += rng.sample(yes, quota[e]) + rng.sample(no, per_engine - quota[e])

    groups: dict[str, list[bool]] = defaultdict(list)
    for item in sorted(items, key=lambda i: _hash(str(seed), i["group"])):
        groups[item["group"]].append(pool[item["item_id"]][1])
    # 删掉的题也算分过：同一个问题以前露过答案，就不能再进封存份
    fixed = {d["group"]: d["split"] for d in col("gold_items").find({"product_id": product_id})}
    words, exclude = brand_config(product_id)
    load = {s: [0, 0] for s in SPLITS}
    for d in col("gold_items").find(live({"product_id": product_id, "item_id": {"$nin": [i["item_id"] for i in items]}})):
        load[d["split"]][0] += bool(find_mentions(d["answer"], words, exclude))
        load[d["split"]][1] += 1
    split = _split(groups, fixed, load)
    return [{**item, "split": split[item["group"]]} for item in items]
