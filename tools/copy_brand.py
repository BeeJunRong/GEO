#!/usr/bin/env python3
"""从旧系统的数据库复制一个品牌：只取品牌设置（products）和事实（brand_facts），写进本库。

用法：
    SOURCE_MONGO_URI=旧库的连接串 python tools/copy_brand.py 产品编号

旧库的库名不是 geo 时，再加 SOURCE_MONGO_DB=库名。
对旧库只查不写。本库已经有这个编号就停下，不覆盖；已经删除、还在回收站里的也算有。
旧库里删掉的事实不复制。连接串里有密码，只从环境变量读，任何时候都不显示。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pymongo import MongoClient  # noqa: E402

from geo.db import col  # noqa: E402
from geo.utils.product_match import own  # noqa: E402
from geo.utils.soft_delete import audit, live  # noqa: E402


def read_source(which: dict) -> tuple[list[dict], list[dict]]:
    """旧库里的品牌和事实。_id 由本库重新生成；公司编号是旧库的，不带过来。"""
    client = MongoClient(os.environ["SOURCE_MONGO_URI"], serverSelectionTimeoutMS=5000)
    db = client[os.environ.get("SOURCE_MONGO_DB") or "geo"]
    return (list(db["products"].find(live(which), {"_id": 0, "company_id": 0})),
            list(db["brand_facts"].find(live(which), {"_id": 0})))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从旧系统的数据库复制一个品牌")
    ap.add_argument("product", help="产品编号 product_id")
    pid = ap.parse_args(argv).product
    if not os.environ.get("SOURCE_MONGO_URI"):
        print("没有复制：先把旧库的连接串写进环境变量 SOURCE_MONGO_URI", file=sys.stderr)
        return 1
    which = {"product_id": own(pid)}
    if col("products").find_one(which) or col("brand_facts").find_one(which):
        print(f"没有复制：本库已经有 {pid} 的数据", file=sys.stderr)
        return 1
    try:
        products, facts = read_source(which)
    except Exception as exc:  # noqa: BLE001  # 报错里可能带地址，只说是哪一种
        print(f"没有复制：读不了旧库（{type(exc).__name__}）", file=sys.stderr)
        return 1
    if len(products) != 1:
        print(f"没有复制：旧库里编号是 {pid} 的品牌有 {len(products)} 个", file=sys.stderr)
        return 1

    if facts:
        col("brand_facts").insert_many(facts)
    col("products").insert_many(products)  # 最后写品牌：中途断了，页面上不会出现只有一半事实的品牌
    audit("brand_copied", target=pid, detail={"facts": len(facts)})
    copied = [col(name).count_documents(which) for name in ("products", "brand_facts")]
    print(f"旧库：品牌 {len(products)} 个，事实 {len(facts)} 条")
    print(f"本库：品牌 {copied[0]} 个，事实 {copied[1]} 条")
    if copied != [len(products), len(facts)]:
        print("两边条数对不上，请先查清楚再用", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
