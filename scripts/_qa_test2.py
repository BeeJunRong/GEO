"""临时：验证问候语回答 + 流式纯文本（非 JSON）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx  # noqa: E402


def stream_text(q: str) -> str:
    out = ""
    ev = ""
    with httpx.Client(base_url="http://127.0.0.1:8010", timeout=90) as c:
        with c.stream("POST", "/api/facts/ask/stream", json={"question": q}) as r:
            for line in r.iter_lines():
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:") and ev == "delta":
                    out += json.loads(line[5:])
    return out


r = httpx.post("http://127.0.0.1:8010/api/facts/ask", json={"question": "你好"}, timeout=60)
print("你好 ->", r.json()["answer"][:80])
t = stream_text("华为")
print("流式华为 ->", t[:120])
print("是否含JSON花括号:", t.strip().startswith("{"))