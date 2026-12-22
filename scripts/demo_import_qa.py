"""A：样例品牌手册导入 + 问答验证（生成式+回溯）。文档保留供前端检视。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import docx  # noqa: E402
import openpyxl  # noqa: E402

from geo.ingest.store import import_document  # noqa: E402
from geo.rag.qa import answer_question  # noqa: E402


PID = "p-huawei-phone"  # 示例数据所属产品


def main() -> None:
    tmp = Path(tempfile.gettempdir())
    dp = tmp / "brand_manual.docx"
    d = docx.Document()
    d.add_paragraph("公司概况：华为手机是华为终端有限公司旗下品牌，成立于2013年。")
    d.add_paragraph("产品参数：Mate 60 电池容量 5000mAh，支持 66W 有线快充。")
    d.add_paragraph("价格：Mate 60 起售价 5499 元，Pro 版 6999 元。")
    d.add_paragraph("公司运行情况：2024 年手机业务营收同比增长 12%。")
    d.save(dp)

    xp = tmp / "brand_price.xlsx"
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "价格"
    ws.append(["型号", "起售价", "电池"])
    ws.append(["Mate 60", "5499元", "5000mAh"])
    ws.append(["Mate 60 Pro", "6999元", "5000mAh"])
    wb.save(xp)

    print("[import manual]", import_document(dp, entity="华为手机", product_id=PID))
    print("[import price]", import_document(xp, entity="华为手机", product_id=PID))

    for q in ["Mate 60 电池容量和起售价是多少", "华为手机 2024 年营收情况",
              "科兰黎诞生于哪一年", "逸仙集团的工厂名称是什么", "量子力学是什么"]:
        r = answer_question(q, product_id=PID)
        print("=" * 12, q)
        print("mode:", r.get("mode"))
        print("answer:", r["answer"][:220])
        for s in r["sources"][:3]:
            print("  source:", s["filename"], s["locator"], "|", s["excerpt"][:60])
    print("\nDEMO done（文档保留供前端检视）")


if __name__ == "__main__":
    main()