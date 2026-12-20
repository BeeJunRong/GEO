"""临时：从 --inspect 的 DOM dump 中提取真实选择器线索。"""
import re
from pathlib import Path

base = Path(__file__).resolve().parents[1] / "artifacts" / "inspect"
login = (base / "doubao_after_login.html").read_text(encoding="utf-8", errors="ignore")
send = (base / "doubao_after_send.html").read_text(encoding="utf-8", errors="ignore")


def tags(t, pat, limit=8):
    return re.findall(pat, t)[:limit]


print("== contenteditable=true tags (login) ==")
for m in tags(login, r'<[a-z]+[^>]*contenteditable=["\']true["\'][^>]*>', 6):
    print(m[:280]); print()

print("== send-class tags (login) ==")
for m in tags(login, r'<[a-z]+[^>]*class=["\'][^"\']*send[^"\']*["\'][^>]*>', 8):
    print(m[:280]); print()

print("== message-class tags (after_send) ==")
for m in tags(send, r'<[a-z]+[^>]*class=["\'][^"\']*message[^"\']*["\'][^>]*>', 12):
    print(m[:220]); print()

print("== question ctx (after_send) ==")
i = send.find("拍照效果好的手机")
if i >= 0:
    print(send[max(0, i - 500):i + 500].replace("\n", " "))
else:
    print("question NOT FOUND in after_send")