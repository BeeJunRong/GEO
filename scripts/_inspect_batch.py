"""临时：分析 batch dump 的引用/工具调用模块，验证 cited 提取可行性。"""
import re
from pathlib import Path

base = Path(__file__).resolve().parents[1] / "artifacts" / "inspect"
for name in ["batch_q-0001.html", "batch_q-0002.html"]:
    p = base / name
    if not p.exists():
        print(name, "missing"); continue
    t = p.read_text(encoding="utf-8", errors="ignore")
    print("=" * 20, name, "len", len(t))
    hrefs = re.findall(r'<a[^>]*href="(https?://[^"]+)"', t)
    uniq = []
    for h in hrefs:
        if h not in uniq:
            uniq.append(h)
    print("external <a href> unique:", len(uniq))
    for h in uniq[:10]:
        print("   ", h[:110])
    # 引用/工具模块标记
    for pat in [r'class="[^"]*(?:tool|reference|source|citation|cite|resource)[^"]*"',
                r'datatype="[^"]*(?:source|reference|citation|tool)[^"]*"',
                r'data-testid="[^"]*(?:source|reference|tool|search)[^"]*"']:
        hits = re.findall(pat, t)[:8]
        if hits:
            print("  marker", pat[:40], "->", [h[:80] for h in hits])
    # 折叠/展开控件
    for kw in ["收起", "展开", "查看", "参考", "来源", "引用", "搜索", "工具"]:
        i = t.find(kw)
        if i >= 0:
            print(f"  kw[{kw}] ctx:", re.sub(r"<[^>]+>", " ", t[max(0, i - 120):i + 120]).replace("\n", " ")[:160])
    print()