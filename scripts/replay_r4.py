"""r4 对账验收（A4 硬闸）：对库内全部 r4 分数做结构+公式一致性重放校验；可选 --llm 重跑对照。

校验项（纯规则，不写库）：维度集合与权重 / rank_pr=1/log2(rank+1) / rubric 档位分值 /
总分归一化公式 / sample_flag 哈希确定性 / mention 与 rank 联动。
背景：2026-12-21 的 9 条 r4 实样已在 2026-12-22 被内容感知重算覆盖（旧失败运行 er-f162255b
于 12-22 00:14 重采集刷新了快照 collected_at，触发合法重打分）；0.5365 锚点已固化为
tests/test_scoring_r4.py 的回归测试。第 10 条快照 q-d5824b98 12-21 未打分原因：
采集失败（答案提取超时，见 eval_runs er-f95e32a5 collect_failures），本次重放补齐。
用法：python scripts/replay_r4.py [--product p-26624fae] [--llm]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.db import col  # noqa: E402
from geo.facts.store import usable_facts  # noqa: E402
from geo.scoring.lexicon import RS_CATEGORY_SCORES, RS_NOT_MENTIONED  # noqa: E402
from geo.scoring.r4 import RULE_VERSION, WEIGHTS, _pr, _sample_flag, score_snapshot  # noqa: E402


def check_doc(doc: dict) -> list[str]:
    errs: list[str] = []
    dims = doc.get("dimensions") or {}
    for name, d in dims.items():
        if name not in WEIGHTS:
            errs.append(f"未知维度 {name}")
        elif d.get("weight") != WEIGHTS[name]:
            errs.append(f"{name} 权重 {d.get('weight')} != {WEIGHTS[name]}")
    rp = dims.get("rank_pr") or {}
    rank = rp.get("rank", 0)
    want = _pr(rank) if rank > 0 else 0.0
    if bool(rp) != (doc.get("rank_status") == "ok"):
        errs.append(f"rank_status={doc.get('rank_status')}，和有没有位次维度对不上")
    elif rp and rp.get("score") != want:
        errs.append(f"rank_pr score {rp.get('score')} != PR({rank})={want}")
    rec = dims.get("recommend") or {}
    if bool(rec) != (doc.get("recommend_status") == "ok"):
        errs.append(f"recommend_status={doc.get('recommend_status')}，和有没有推荐维度对不上")
    cat = rec.get("category")
    if dims.get("mention", {}).get("score") == 0.0:
        if cat != RS_NOT_MENTIONED or rec.get("score") != 0.0:
            errs.append(f"未提及但 recommend={cat}/{rec.get('score')}，应为 {RS_NOT_MENTIONED}/0")
    elif rec and cat not in RS_CATEGORY_SCORES:
        errs.append(f"recommend 档位非法: {cat}")
    elif rec and rec.get("score") != RS_CATEGORY_SCORES[cat]:
        errs.append(f"recommend score {rec.get('score')} != {RS_CATEGORY_SCORES[cat]}")
    wsum = sum(d["weight"] for d in dims.values())
    total = round(sum(d["score"] * d["weight"] for d in dims.values()) / wsum, 4)
    if doc.get("total_score") != total:
        errs.append(f"total {doc.get('total_score')} != 重算 {total}（分母 {wsum}）")
    if doc.get("sample_flag") != _sample_flag(doc.get("snapshot_id")):
        errs.append("sample_flag 与 sha1 稳定哈希不一致")
    if dims.get("mention", {}).get("score") == 0.0 and rank != 0:
        errs.append("未提及但 rank!=0")
    return errs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", default="p-26624fae")
    ap.add_argument("--llm", action="store_true", help="重跑抽取+rubric 对照（每快照 2 次 LLM，允许抖动差异）")
    args = ap.parse_args()

    docs = list(col("scores").find({"rule_version": RULE_VERSION, "product_id": args.product}))
    snaps = {s["_id"]: s for s in col("eval_snapshots").find({"product_id": args.product})}
    print(f"{RULE_VERSION} 分数 {len(docs)} 条 / 快照 {len(snaps)} 条（product={args.product}）")

    scored = {d["snapshot_id"] for d in docs}
    missing = [str(sid) for sid in snaps if sid not in scored]
    if missing:
        print(f"未打分快照: {missing}（q-d5824b98 缺席原因=12-21 采集失败超时；现库已补齐则此行不出现）")

    bad = 0
    for d in docs:
        errs = check_doc(d)
        if errs:
            bad += 1
            print(f"[FAIL] {d['snapshot_id']}: " + "; ".join(errs))
    print(f"结构+公式校验: {'全部一致' if bad == 0 else f'{bad} 条不一致'}")

    if args.llm:
        prod = col("products").find_one({"product_id": args.product}) or {}
        brand = prod.get("name", "")
        facts = usable_facts(args.product, expired=True)
        same_rank = same_rec = n = 0
        for d in docs:
            snap = snaps.get(d["snapshot_id"])
            if not snap:
                continue
            n += 1
            new, _, _ = score_snapshot(snap, brand, fact_entries=facts, llm_enabled=True)
            r_old = (d["dimensions"].get("rank_pr") or {}).get("rank")
            r_new = (new["dimensions"].get("rank_pr") or {}).get("rank")
            c_old = (d["dimensions"].get("recommend") or {}).get("category")
            c_new = (new["dimensions"].get("recommend") or {}).get("category")
            same_rank += r_old == r_new
            same_rec += c_old == c_new
            if r_old != r_new or c_old != c_new:
                print(f"[抖动] {d['snapshot_id']}: rank {r_old}→{r_new}, rec {c_old}→{c_new}")
        print(f"LLM 重放对照 {n} 条：rank 一致 {same_rank}/{n}，档位一致 {same_rec}/{n}（进抽检面板复核）")

    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
