"""M6 自检：知识库问答（验证导入+回溯）+ 无召回不编造。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import docx  # noqa: E402

from geo.db import col  # noqa: E402
from geo.ingest.store import import_document  # noqa: E402
from geo.rag.qa import answer_question  # noqa: E402


PID = "p-huawei-phone"  # 示例数据所属产品


def main() -> None:
    ok = True
    p = Path(tempfile.gettempdir()) / "m6_qa.docx"
    d = docx.Document()
    d.add_paragraph("华为手机 电池容量 5000mAh，起售价 5499 元")
    d.save(p)
    import_document(p, entity="华为手机", product_id=PID)

    r = answer_question("华为手机电池容量是多少", product_id=PID)
    hit = ("5000mAh" in r["answer"]) and len(r["sources"]) > 0 and bool(r["sources"][0].get("locator"))
    print("[qa 命中+回溯]", bool(hit)); ok = ok and hit

    r2 = answer_question("量子力学是什么", product_id=PID)
    nohit = "无相关内容" in r2["answer"]
    print("[qa 无相关内容]", nohit); ok = ok and nohit

    tf = ["m6_qa.docx"]
    tdocs = [d["doc_id"] for d in col("documents").find({"filename": {"$in": tf}})]
    col("doc_chunks").delete_many({"doc_id": {"$in": tdocs}})
    col("brand_facts").delete_many({"source_type": "doc", "doc_id": {"$in": tdocs}})
    col("documents").delete_many({"filename": {"$in": tf}})
    print("\n==== M6 自检:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()