"""M2 自检：事实录入幂等/冲突/校验 + 诊断可追溯、可重做。用法：python scripts/verify_m2.py"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import col  # noqa: E402
from geo.diagnosis.engine import run_diagnosis  # noqa: E402
from geo.facts.store import add_fact  # noqa: E402

ENT = "华为手机"
PID = "p-huawei-phone"  # 示例数据所属产品


def main() -> None:
    ok = True

    # 1. 录入幂等
    f1 = add_fact(ENT, "华为 Mate 70 起售价 5499 元", "price", "https://example.com/a", product_id=PID)
    f1b = add_fact(ENT, "华为 Mate 70 起售价 5499 元", "price", "https://example.com/a", product_id=PID)
    print("[1] 幂等同 id:", f1["fact_id"] == f1b["fact_id"])
    ok = ok and f1["fact_id"] == f1b["fact_id"]

    # 2. 冲突标记
    add_fact(ENT, "华为手机电池容量 5000mAh", "spec", "https://example.com/c", product_id=PID)
    f2 = add_fact(ENT, "华为手机电池容量 6000mAh", "spec", "https://example.com/d", product_id=PID)
    print("[2] 冲突标记:", f2["conflict_flag"])
    ok = ok and f2["conflict_flag"]

    # 3. source_url 必填
    try:
        add_fact(ENT, "x", "spec", "", product_id=PID)
        print("[3] FAIL url 未强制")
        ok = False
    except ValueError:
        print("[3] OK url 强制")

    # 4. 诊断产出 + 可追溯 + 再诊断一次结果一样
    r = run_diagnosis("formal", "doubao", ENT, product_id=PID)
    print("[4] diagnose:", r)
    gaps = list(col("gap_reports").find({"question_set_version": "formal", "platform": "doubao"}))
    vis = [g for g in gaps if g["gap_type"] == "visibility"]
    traceable = all(g.get("evidence") for g in gaps)
    print("[4] visibility gaps:", len(vis), "| 全部带 evidence:", traceable)
    ok = ok and len(vis) >= 1 and traceable

    r2 = run_diagnosis("formal", "doubao", ENT, product_id=PID)
    print("[4] 再诊断一次，缺口数一样:", r2["gaps"] == r["gaps"])
    ok = ok and r2["gaps"] == r["gaps"]

    print("\n==== M2 自检:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()