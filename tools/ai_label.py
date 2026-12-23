"""用两个本地模型给题目做 AI 标注，或者从资料里摘事实、审事实，结果写成 JSONL，可以中断后接着跑。

  python tools/ai_label.py --items items.jsonl --facts facts.json --out labels.jsonl --models 模型A 模型B
  python tools/ai_label.py --extract chunks.jsonl --out extracted.jsonl --models 模型A 模型B
  python tools/ai_label.py --review to_review.jsonl --out reviews.jsonl --models 模型A 模型B

输入文件用 tools/gold_ai.py export 导出，结果用它的 import 存回去。
只连本机的 Ollama（--url），内容不会发到外面。两个模型轮流加载，所以先用 A 跑完全部再用 B。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.evalset.ai_labeler import GUIDELINE, extract_facts, label_item, review_facts  # noqa: E402


class NotCached(Exception):
    """这一步要等另一个模型先跑完。"""


class Cached:
    """每次问答都存盘：中断后不用重问，换模型时也不用来回加载。"""

    def __init__(self, url: str, model: str, path: Path, ctx: int) -> None:
        self.url, self.model, self.path, self.ctx, self.live = url, model, path, ctx, False
        self.seen: dict[str, dict] = {}
        self.lock = threading.Lock()
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                self.seen[r["key"]] = r["out"]

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        key = hashlib.sha256("\0".join((self.model, system, user, json.dumps(schema, sort_keys=True))).encode()).hexdigest()
        if key not in self.seen:
            if not self.live:
                raise NotCached
            out = self._ask(system, user, schema)
            with self.lock, self.path.open("a", encoding="utf-8") as f:
                self.seen[key] = out
                f.write(json.dumps({"key": key, "out": out}, ensure_ascii=False) + "\n")
        return self.seen[key]

    def _ask(self, system: str, user: str, schema: dict) -> dict:
        # 有的模型不理会 format 参数，所以把格式也写进提示，拿到后再逐项检查
        user = f"{user}\n\n只输出一个 JSON 对象，不要写别的。格式：\n{json.dumps(sample(schema), ensure_ascii=False)}"
        for attempt in range(4):
            body = {"model": self.model, "stream": False, "think": False, "format": schema, "keep_alive": "10m",
                    "options": {"temperature": 0.3 * bool(attempt), "seed": attempt, "num_ctx": self.ctx,
                                "num_predict": 4096},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=900) as r:
                    text = json.load(r)["message"]["content"]
                out = json.loads(text[text.index("{"):text.rindex("}") + 1])
                if fits(out, schema):
                    return out
            except (OSError, ValueError, KeyError):
                time.sleep(2)
        raise RuntimeError("模型四次都没有按格式回答")


def sample(schema: dict) -> object:
    """把 JSON Schema 变成一个示例，写进提示。"""
    kind = schema["type"]
    if kind == "object":
        return {k: sample(v) for k, v in schema["properties"].items()}
    if kind == "array":
        return [sample(schema["items"])]
    return {"string": "|".join(schema.get("enum", [])) or "文字", "boolean": True, "integer": 1}[kind]


def fits(value: object, schema: dict) -> bool:
    kind = schema["type"]
    if kind == "object":
        return isinstance(value, dict) and all(k in value and fits(value[k], v) for k, v in schema["properties"].items())
    if kind == "array":
        return isinstance(value, list) and all(fits(v, schema["items"]) for v in value)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    return isinstance(value, str) and value in schema.get("enum", [value])


def run(rows: list[dict], key: str, work, chats: dict[str, Cached], parallel: int = 1) -> tuple[dict[str, dict], dict[str, str]]:
    """每一步都可能要看另一个模型的结果，所以轮流跑几趟，每趟只加载一个模型。"""
    done: dict[str, dict] = {}
    errors: dict[str, str] = {}
    models = list(chats)
    for turn in range(12):
        for m, c in chats.items():
            c.live = m == models[turn % 2]

        def one(row: dict) -> None:
            try:
                done[row[key]] = work(row)
                errors.pop(row[key], None)
            except NotCached:
                pass
            except Exception as exc:  # noqa: BLE001  # 一条出错不影响其他的
                errors[row[key]] = type(exc).__name__

        todo = [r for r in rows if r[key] not in done]
        with ThreadPoolExecutor(parallel) as pool:
            for n, _ in enumerate(pool.map(one, todo), 1):
                if n % 20 == 0:
                    print(f"第 {turn + 1} 趟 {models[turn % 2]}：{n}/{len(todo)}，已完成 {len(done)}", flush=True)
        if len(done) + len(errors) == len(rows):
            break
    return done, errors


def read(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--items", type=Path, help="要标的题")
    what.add_argument("--extract", type=Path, help="要摘事实的资料")
    what.add_argument("--review", type=Path, help="要审的事实")
    ap.add_argument("--facts", type=Path, help='标题目时用的事实库：{"版本号": [事实, …]}')
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--models", nargs=2, required=True)
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--ctx", type=int, default=16384)
    ap.add_argument("--parallel", type=int, default=1, help="同时问几条；要和 Ollama 的 OLLAMA_NUM_PARALLEL 一致")
    a = ap.parse_args()
    if a.items and not a.facts:
        ap.error("标题目时要给 --facts")
    if urlsplit(a.url).hostname not in ("127.0.0.1", "localhost"):
        sys.exit("只允许连本机的模型服务")

    chats = {m: Cached(a.url, m, a.out.with_suffix(f".{i}.cache.jsonl"), a.ctx) for i, m in enumerate(a.models)}
    if a.items:
        facts = json.loads(a.facts.read_text(encoding="utf-8"))
        rows, key = read(a.items), "item_id"
        done, errors = run(rows, key, lambda x: {"guideline": GUIDELINE, "facts_version": x.get("facts_version"), "answers": label_item(
            x, facts.get(x.get("facts_version") or "", []), chats)}, chats, a.parallel)
    elif a.extract:
        rows, key = read(a.extract), "chunk_id"
        done, errors = run(rows, key, lambda x: {"facts": extract_facts(x, chats)}, chats, a.parallel)
    else:
        rows, key = read(a.review), "fact_id"
        done, errors = run(rows, key, lambda x: {"fact": x["fact"], **review_facts(
            x["entity"], [x["fact"]], x["source"], chats)[0]}, chats, a.parallel)
    a.out.write_text("".join(json.dumps({key: x[key], "models": a.models, **done[x[key]]}, ensure_ascii=False) + "\n"
                             for x in rows if x[key] in done), encoding="utf-8")
    print(f"完成 {len(done)}/{len(rows)}，出错 {len(errors)}：{errors}")


if __name__ == "__main__":
    main()
