"""M5 自检：文档导入(docx/xlsx)+幂等+候选确认+RAG召回+缺召回不生成。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.content.generator import generate_for_gap  # noqa: E402
from geo.db import col  # noqa: E402
from geo.ingest.store import import_document  # noqa: E402
from geo.rag.index import retrieve  # noqa: E402


ENT = "华为手机"
PID = "p-huawei-phone"  # 示例数据所属产品


def main() -> None:
    ok = True
    import docx
    import openpyxl

    tmp = Path(tempfile.gettempdir())
    xlsx = tmp / "m5_test.xlsx"
    wb = openpyxl.Workbook(); wb.active.append(["华为手机", "电池容量", "5000mAh"]); wb.save(xlsx)
    docx_p = tmp / "m5_test.docx"
    d = docx.Document(); d.add_paragraph("华为手机 起售价 5499 元"); d.save(docx_p)

    r1 = import_document(xlsx, entity=ENT, product_id=PID); r2 = import_document(docx_p, entity=ENT, product_id=PID)
    print("[import xlsx]", r1); ok = ok and r1["chunks"] >= 1
    print("[import docx]", r2); ok = ok and r2["chunks"] >= 1
    r1b = import_document(xlsx, entity=ENT, product_id=PID)
    print("[import 幂等]", r1b["reused"]); ok = ok and r1b["reused"]

    fid = None
    for f in col("brand_facts").find({"entity": "华为手机", "fact": {"$regex": "5000mAh"}}):
        if f.get("confirmed") is False:
            fid = f["fact_id"]; break
    print("[候选事实待确认]", fid is not None); ok = ok and fid is not None
    if fid:
        col("brand_facts").update_one({"fact_id": fid}, {"$set": {"confirmed": True}})

    rec = retrieve("华为手机 电池容量 5000mAh", entity=ENT, product_id=PID)
    hit = any(f["fact_id"] == fid for f in rec) if fid else False
    print("[RAG 召回命中]", hit); ok = ok and hit

    col("gap_reports").insert_one({"report_id": "gap-tmp-m5", "question_id": "-", "gap_type": "coverage",
                                   "severity": "high", "evidence": "tmp", "question_set_version": "v1",
                                   "platform": "doubao", "entity": "无实体Y"})
    res = generate_for_gap("gap-tmp-m5", entity="无实体Y", product_id=PID)
    print("[缺召回→不生成]", res["status"] == "pending_fact"); ok = ok and res["status"] == "pending_fact"

    col("gap_reports").delete_many({"report_id": "gap-tmp-m5"})
    col("pending_facts").delete_many({"gap_id": "gap-tmp-m5"})
    col("content_drafts").delete_many({"gap_id": "gap-tmp-m5"})
    tfiles = ["m5_test.xlsx", "m5_test.docx"]
    tdocs = [d["doc_id"] for d in col("documents").find({"filename": {"$in": tfiles}})]
    col("doc_chunks").delete_many({"doc_id": {"$in": tdocs}})
    col("brand_facts").delete_many({"source_type": "doc", "doc_id": {"$in": tdocs}})
    col("documents").delete_many({"filename": {"$in": tfiles}})

    print("\n==== M5 自检:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()