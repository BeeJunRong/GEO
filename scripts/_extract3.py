"""临时 v3：定位豆包答案中的引用/来源链接结构（R-15）。"""
import re
from pathlib import Path

base = Path(__file__).resolve().parents[1] / "artifacts" / "inspect"
send = (base / "doubao_after_send.html").read_text(encoding="utf-8", errors="ignore")

print("== external <a href> (first 25 unique) ==")
hrefs = re.findall(r'<a[^>]*href="(https?://[^"]+)"', send)
seen = []
for h in hrefs:
    if h not in seen:
        seen.append(h)
for h in seen[:25]:
    print(h)
print("total unique hrefs:", len(seen))
print()

print("== datatype with source/reference/citation ==")
for m in re.findall(r'datatype="[^"]*(?:source|reference|citation|cite)[^"]*"', send)[:15]:
    print(m)
print()

print("== class with resource/source/cite/reference ==")
for m in re.findall(r'class="[^"]*(?:resource|source|cite|reference)[^"]*"', send)[:15]:
    print(m[:160])
print()

# 答案气泡附近：找 assistant 消息内的链接/引用标记
i = send.find("data-message-role")
print("== first data-message-role ctx ==")
print(send[i - 200:i + 600].replace("\n", " ") if i >= 0 else "none")