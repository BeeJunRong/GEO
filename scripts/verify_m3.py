"""M3 自检：校验规则 + 缺事实不生成 + 投放登记 + LLM 探活（探活仅报告，不强制）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.content.generator import generate_for_gap  # noqa: E402
from geo.content.verifier import verify_draft  # noqa: E402
from geo.db import col  # noqa: E402
from geo.llm.client import probe  # noqa: E402
from geo.publish.records import register_publish  # noqa: E402

FACTS = [{"fact_id": "f-x", "fact": "测试产品电池容量 5000mAh", "source_url": "https://e.com/1"}]
PID = "p-verify-m3"


def main() -> None:
    ok = True
    good = {"title": "t", "summary": "", "body_paragraphs": ["电池容量 5000mAh"],
            "used_fact_ids": ["f-x"], "source_urls": ["https://e.com/1"]}
    p, r = verify_draft(good, FACTS)
    print("[verifier 通过用例]", p, r); ok = ok and p

    for name, mut in [
        ("数字不可追溯", {"body_paragraphs": ["电池容量 6000mAh"]}),
        ("绝对化用语", {"body_paragraphs": ["电池容量 5000mAh，全网最好"]}),
        ("来源越界", {"source_urls": ["https://evil.com"]}),
        ("fact_id 越界", {"used_fact_ids": ["f-zz"]}),
    ]:
        d = {**good, **mut}
        p2, r2 = verify_draft(d, FACTS)
        print(f"[verifier 拦截:{name}]", (not p2)); ok = ok and (not p2)

    # 缺事实不生成（临时 gap + 无事实实体）
    col("gap_reports").insert_one({"report_id": "gap-tmp-m3", "question_id": "-", "gap_type": "coverage",
                                   "severity": "high", "evidence": "tmp", "question_set_version": "v1",
                                   "platform": "doubao", "entity": "无事实实体X"})
    res = generate_for_gap("gap-tmp-m3", entity="无事实实体X", product_id=PID)
    print("[缺事实→待补]", res["status"]); ok = ok and res["status"] == "pending_fact"

    try:
        register_publish(res["draft_id"], "test-channel", "https://x", "tester")
        print("[FAIL] 未双审草稿被允许投放"); ok = False
    except ValueError:
        print("[审核门拦截未双审草稿] OK")
    # Positive path: only a draft with both human approvals may be registered.
    col("content_drafts").update_one({"draft_id": res["draft_id"]}, {"$set": {
        "status": "approved",
        "reviews": {"content": {"decision": "approved"}, "fact": {"decision": "approved"}},
    }})
    rec = register_publish(res["draft_id"], "test-channel", "https://x", "tester")
    print("[双审后投放登记]", bool(rec.get("record_id"))); ok = ok and bool(rec.get("record_id"))

    # 清理临时数据
    col("gap_reports").delete_many({"report_id": "gap-tmp-m3"})
    col("pending_facts").delete_many({"gap_id": "gap-tmp-m3"})
    col("content_drafts").delete_many({"gap_id": "gap-tmp-m3"})
    col("publish_records").delete_many({"draft_id": res["draft_id"]})

    reach, note = probe()
    print("[LLM 探活]", reach, note, "（False 则标未验证 R-05）")
    print("\n==== M3 自检:", "PASS" if ok else "FAIL", "====")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()