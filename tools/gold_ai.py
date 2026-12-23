#!/usr/bin/env python3
"""AI 标注的进出口：从数据库导出要标的，把标好的存回去。标注本身用 tools/ai_label.py，在有显卡的机器上跑。

用法：
    python tools/gold_ai.py export --product 产品编号 --dir 目录     # 写出 chunks、to_review、items（.jsonl）和 facts.json
    python tools/gold_ai.py import --product 产品编号 --extracted extracted.jsonl
    python tools/gold_ai.py import --product 产品编号 --reviews reviews.jsonl
    python tools/gold_ai.py import --product 产品编号 --labels labels.jsonl
    python tools/gold_ai.py check labels.jsonl                        # 用难题检查这两个模型标得准不准，不连数据库

顺序：摘事实、审事实、固定版本，再标题目。导出的文件里有真实回答和客户资料，不要放进仓库，用完删掉。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geo.evalset.agreement import agreed  # noqa: E402
from geo.evalset.ai_labeler import GUIDELINE  # noqa: E402
from geo.evalset.metrics import POINTS, score_exam  # noqa: E402
from geo.evalset.store import LabelError, save_ai_labels, to_label  # noqa: E402
from geo.facts.ai_review import apply_review, save_extracted, to_extract, to_review  # noqa: E402


def _read(path: str) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def _lines(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows), encoding="utf-8")


def export(product_id: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    items, facts = to_label(product_id)
    todo, chunks = to_review(product_id), to_extract(product_id)
    _lines(folder / "chunks.jsonl", chunks)
    _lines(folder / "items.jsonl", items)
    _lines(folder / "to_review.jsonl", todo)
    (folder / "facts.json").write_text(json.dumps(facts, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"导出 {len(items)} 道题、{len(facts)} 版事实库、{len(todo)} 条要审的事实、{len(chunks)} 段资料")


def check(path: str) -> None:
    """拿标准答案去对：每个模型各自对多少，两边一致的部分对多少。"""
    items = _read(str(ROOT / "tests" / "data" / "gold_hard.jsonl"))
    golds = {i["item_id"]: i["gold"] for i in items}
    answers = {r["item_id"]: r["answers"] for r in _read(path)}
    if golds.keys() != answers.keys():
        sys.exit("这份标注不是难题的，没法对")
    both = {k: x for k, v in answers.items() if (x := agreed(*v.values()))}
    rows = {m: (golds, {k: v[m] for k, v in answers.items()}) for m in next(iter(answers.values()))}
    rows["两边一致的部分"] = (both, golds)
    for name, (gold, out) in rows.items():
        res = score_exam([i for i in items if i["item_id"] in gold], gold, out)["points"]
        print(f"{name}：" + "，".join(f"{label} {res[p]['k']}/{res[p]['n']}" for p, label in POINTS.items()))
    claims = [f for x in both.values() for f in x["facts"]]
    print(f"说不拢的：有没有提到 {len(items) - len(both)} 题，推荐 {sum('recommend' in x['skip'] for x in both.values())} 题，"
          f"位次 {sum('rank' in x['skip'] for x in both.values())} 题，说法 {sum(f['disputed'] for f in claims)}/{len(claims)} 条")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e, i, c = sub.add_parser("export"), sub.add_parser("import"), sub.add_parser("check")
    for p in (e, i):
        p.add_argument("--product", required=True)
    e.add_argument("--dir", type=Path, required=True)
    what = i.add_mutually_exclusive_group(required=True)
    what.add_argument("--extracted")
    what.add_argument("--reviews")
    what.add_argument("--labels")
    c.add_argument("path")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        export(a.product, a.dir)
    elif a.cmd == "check":
        check(a.path)
    elif a.extracted:
        rows = _read(a.extracted)
        done = save_extracted(a.product, rows, rows[0]["models"] if rows else [])
        print(f"摘出 {sum(len(r['facts']) for r in rows)} 条：通过 {done['kept']} 条，待人确认 {done['to_human']} 条，其余是重复的")
    elif a.reviews:
        rows = _read(a.reviews)
        done = apply_review(a.product, rows, rows[0]["models"] if rows else [])
        print(f"通过 {done['kept']} 条，退回待确认 {done['to_human']} 条，没动 {len(rows) - sum(done.values())} 条")
    else:
        rows = _read(a.labels)
        if any(r["guideline"] != GUIDELINE for r in rows):
            print("标注规则已经改过，请重新标", file=sys.stderr)
            return 1
        try:
            print(f"存了 {save_ai_labels(a.product, rows)} 道题的 AI 标注")
        except LabelError as exc:
            print(f"没有存：{exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
