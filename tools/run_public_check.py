#!/usr/bin/env python3
"""公开题体检：用 Face4RAG 的中文题看事实比对有没有明显的毛病。说明见 docs/26。

用法：
    python tools/run_public_check.py            # 第一次会下载约 13 MB，放在 artifacts/raw/，不进仓库
    python tools/run_public_check.py --llm off  # 只用规则

每题给一段参考资料和一段回答，标好了两者是否一致。它不是品牌内容，也没有「查不到」这一类，
所以只报一致/不一致的混淆表，分数不和自己的评测集合在一起。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Any, Callable

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geo.config import get_settings  # noqa: E402
from geo.evalset.system import judge  # noqa: E402
from geo.llm.client import complete_json  # noqa: E402

# 数据：https://huggingface.co/datasets/yq27/Face4RAG，许可证 Apache-2.0（2026-12-22 在页面上核对）
# 论文：Xu 等，Face4RAG，KDD 2024，https://arxiv.org/abs/2407.01080
NAME = "synthetic_dataset.csv"
URL = ("https://huggingface.co/datasets/yq27/Face4RAG/resolve/01580b2ecbcdb420021914d25d1bd271be16e7a0/"
       f"Face4RAG_Benchmark/{NAME}")
SHA256 = "1dea4e008c2f01b08e6d5ccf998043f7eeefffaa5735e6c64123506732614a31"
FOLDER = ROOT / "artifacts" / "raw" / "face4rag"
SEED = 20261222


def fetch(path: Path) -> None:
    """没有就下载；不管是下载的还是手动放的，指纹对不上就不用。"""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        try:
            with httpx.stream("GET", URL, follow_redirects=True, timeout=60) as r:
                r.raise_for_status()
                with open(part, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
        except httpx.HTTPError as e:
            sys.exit(f"下载失败：{e}\n可以手动下载 {URL}\n放到 {path}")
        part.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
        sys.exit(f"{path} 的指纹和公布的不一样，可能没下完整。删掉它再运行一次")


def sample(path: Path, n: int) -> list[dict[str, str]]:
    """一致和不一致各抽一半，每次抽到的都一样。"""
    csv.field_size_limit(10 ** 8)
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    rng = random.Random(SEED)
    good = [r for r in rows if r["label"] == "正确"]
    bad = [r for r in rows if r["label"] != "正确"]
    if not good or not bad:
        sys.exit(f"标签的写法和预期的不一样：{sorted({r['label'] for r in rows})[:5]}")
    return [r for part in (good, bad) for r in rng.sample(part, min(n // 2, len(part)))]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[。！？!?；;])|\n", text) if s.strip(" \n。！？!?；;")]


def check(rows: list[dict[str, Any]], llm: Callable | None) -> tuple[dict[tuple[str, str], int], list[dict[str, Any]]]:
    """逐句对照参考资料：每一句都有依据才算一致。返回混淆表和判错的题（只记编号，不存原文）。"""
    table = {(a, b): 0 for a in ("一致", "不一致") for b in ("判为一致", "判为不一致", "没有测到")}
    mistakes = []
    failed: list[str] = []

    def ask(system: str, user: str) -> dict[str, Any]:  # 模型出错时比对会写「查不到」，在这里记下来，免得算成判错
        try:
            return llm(system, user)
        except Exception as e:
            failed.append(str(e))
            raise

    for r in rows:
        failed.clear()
        facts = [{"fact_id": f"r-{i}", "fact": s, "confirmed": True} for i, s in enumerate(_sentences(r["reference"]), 1)]
        want = "一致" if r["label"] == "正确" else "不一致"
        verdicts: set[str] = set()
        try:
            for s in _sentences(r["answer"]):
                verdicts.add(judge({"span": s, "start": 0, "claim": s, "category": ""}, facts, [],
                                   llm=ask if llm else None)["verdict"])
            got = "判为一致" if verdicts == {"supported"} else "判为不一致"
            if failed and "contradicted" not in verdicts:
                got = "没有测到"
        except Exception:  # noqa: BLE001  一题出错只算没有测到
            verdicts, got = set(), "没有测到"
        table[want, got] += 1
        if got != f"判为{want}":
            mistakes.append({"id": r["id"], "type": r["type"], "want": want, "got": got,
                             "unverified_only": got == "判为不一致" and "contradicted" not in verdicts})
    return table, mistakes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用公开中文题检查事实比对")
    ap.add_argument("-n", type=int, default=200, help="抽多少题，默认 200")
    ap.add_argument("--llm", choices=("on", "off"), default="on", help="off：只用规则")
    a = ap.parse_args(argv)
    if a.llm == "on" and not get_settings().llm_base_url:
        sys.exit("没有配置模型地址 LLM_BASE_URL。先配好，或者加 --llm off 只用规则")
    fetch(FOLDER / NAME)
    rows = sample(FOLDER / NAME, a.n)
    table, mistakes = check(rows, complete_json if a.llm == "on" else None)
    print(f"Face4RAG 抽 {len(rows)} 题，{'用了模型' if a.llm == 'on' else '只用规则'}。只当体检用，不和自己的评测集合在一起。\n")
    print("标准答案\t判为一致\t判为不一致\t没有测到")
    for want in ("一致", "不一致"):
        print("\t".join([want, *(str(table[want, got]) for got in ("判为一致", "判为不一致", "没有测到"))]))
    vague = sum(m["want"] == "一致" and m["unverified_only"] for m in mistakes)
    print(f"\n本来一致却判成不一致的，有 {vague} 题只是因为「查不到」，并没有判矛盾。")
    out = FOLDER / "mistakes.json"
    out.write_text(json.dumps(mistakes, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"判错的题号和错误类型存在 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
