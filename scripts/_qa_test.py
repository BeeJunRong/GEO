"""临时：验证问答从手动事实回答。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx  # noqa: E402

r = httpx.post("http://127.0.0.1:8010/api/facts/ask",
               json={"question": "华为mate70起售价是多少"}, timeout=90)
print("status", r.status_code)
d = r.json()
print("answer:", d["answer"][:200])
print("sources:", [(s["filename"], s["locator"]) for s in d["sources"]])