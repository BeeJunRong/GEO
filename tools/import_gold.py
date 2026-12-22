#!/usr/bin/env python3
"""把一批已有的回答导入评测集。

用法：
    python tools/import_gold.py 回答.jsonl --product 产品编号 --seed 1 [--map 对照.json] [--dry-run]

输入一行一个 JSON。只取七项：问题 question、回答 answer、引擎 engine、通道 channel、日期 date、
模型 model、是否提到品牌 mentioned（只用来抽样，不存）。文件里的其他内容不读进系统。
日期认 2026-12-05、2026/12/5、2026年12月5日；没有就空着，写了却认不出的会报错。
字段名不一样时写一个对照文件，values 里可以换掉取值的叫法：

    {"question": "q", "answer": "text", "values": {"channel": {"API": "official_api", "客户端": "desktop"}}}

通道只能是 official_api、c_web、desktop、synthetic。
屏幕上只显示条数，不显示问题和回答。回答文件不要放进仓库。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.evalset.importer import import_answers, read_rows  # noqa: E402
from geo.evalset.store import save_items  # noqa: E402
from geo.utils.soft_delete import audit  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把一批已有的回答导入评测集")
    ap.add_argument("path", help="回答 JSONL")
    ap.add_argument("--product", required=True, help="产品编号 product_id")
    ap.add_argument("--seed", type=int, required=True, help="抽样种子；同一份文件用同一个数，抽出来的题一样")
    ap.add_argument("--map", help="字段对照文件（JSON）")
    ap.add_argument("--per-engine", type=int, default=20, help="每个引擎抽几条")
    ap.add_argument("--mentioned", type=int, default=70, help="其中提到品牌的共几条")
    ap.add_argument("--dry-run", action="store_true", help="只看能抽出多少，不存")
    a = ap.parse_args(argv)
    try:
        mapping = json.loads(Path(a.map).read_text(encoding="utf-8-sig")) if a.map else None
        rows = read_rows(a.path, mapping)
        items = import_answers(rows, a.product, a.per_engine, a.mentioned, seed=a.seed)
    except (ValueError, OSError) as exc:
        print(f"没有导入：{exc}", file=sys.stderr)
        return 1

    split = Counter(i["split"] for i in items)
    questions = Counter(s for _, s in {(i["group"], i["split"]) for i in items})
    print(f"读到 {len(rows)} 条，抽出 {len(items)} 条，提到品牌的 {a.mentioned} 条")
    print("每个引擎：" + "，".join(f"{e} {n} 条" for e, n in sorted(Counter(i["engine"] for i in items).items())))
    print(f"练习份 {split['practice']} 条（{questions['practice']} 个问题），"
          f"封存份 {split['sealed']} 条（{questions['sealed']} 个问题）")
    if a.dry_run:
        print("只是试算，没有存")
        return 0
    added = save_items(items)
    audit("goldset_imported", target=a.product, detail={"added": added, "sampled": len(items), "seed": a.seed})
    print(f"新存 {added} 条，已经有的 {len(items) - added} 条没有动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
