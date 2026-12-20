"""临时 v2：定位助手答案的消息行结构 / 角色标记。"""
import re
from pathlib import Path

base = Path(__file__).resolve().parents[1] / "artifacts" / "inspect"
send = (base / "doubao_after_send.html").read_text(encoding="utf-8", errors="ignore")

i = send.find("data-message-list-conversation")
print("== message-list container ctx ==")
print(send[i - 100:i + 1500].replace("\n", " ") if i >= 0 else "not found")
print()

print("== role/assistant/testid attributes ==")
for pat in [r'data-[a-z-]*role[a-z-]*="[^"]*"', r'data-testid="[^"]*"', r'aria-label="[^"]*"']:
    hits = re.findall(pat, send)[:15]
    print(pat, "->", hits)
print()

print("== ProseMirror tags in after_send ==")
for m in re.findall(r'<[a-z]+[^>]*class=["\'][^"\']*ProseMirror[^"\']*["\'][^>]*>', send)[:5]:
    print(m[:200])
print()

# 用户问句之后的文本（近似答案起点）
qi = send.find("拍照效果好的手机")
if qi >= 0:
    seg = send[qi:qi + 4000]
    # 去掉标签看纯文本流
    text = re.sub(r"<[^>]+>", " ", seg)
    text = re.sub(r"\s+", " ", text)
    print("== text after question (first 1200) ==")
    print(text[:1200])