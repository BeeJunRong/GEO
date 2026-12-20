"""临时：验证 /api/facts/ask/stream SSE 流式输出。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx  # noqa: E402

with httpx.Client(base_url="http://127.0.0.1:8010", timeout=90) as c:
    with c.stream("POST", "/api/facts/ask/stream", json={"question": "Mate 60 电池容量"}) as r:
        print("status", r.status_code, r.headers.get("content-type"))
        n = 0
        deltas = 0
        for line in r.iter_lines():
            if line.startswith("event: delta"):
                deltas += 1
            if n < 10:
                print(line[:90])
            n += 1
        print("... total lines:", n, "delta events:", deltas)