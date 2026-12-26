"""英文界面：每一句都有英文，要填的位置对得上（docs/32 §3）。"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"
WORDS = json.loads((FRONT / "src/i18n/en.json").read_text(encoding="utf-8"))
HAN = re.compile(r"[\u3400-\u9fff]")
NAMES = ("GEO 发稿助手", "广告")  # 扩展的名字、要照原样填的标记


def test_the_same_blanks_on_both_sides():
    bad = [zh for zh, en in WORDS.items() if sorted(re.findall(r"\{\d+\}", zh)) != sorted(set(re.findall(r"\{\d+\}", zh)) & set(re.findall(r"\{\d+\}", en)))]
    assert bad == []


def test_no_chinese_left_in_the_english():
    left = []
    for zh, en in WORDS.items():
        for name in NAMES:
            en = en.replace(name, "")
        if HAN.search(en):
            left.append((zh, en))
    assert left == []


def test_what_the_assistant_says_has_english():
    from geo.work import assistant

    said = {look.label for look in assistant.LOOKS.values()} | {text for _, text, _ in assistant.HOW}
    said |= set(re.findall(r"""\bsay\("([^"]+)\"""", Path(assistant.__file__).read_text(encoding="utf-8")))
    assert len(said) > 60
    assert [x for x in said if HAN.search(x) and x not in WORDS] == []


def test_every_line_on_the_pages_has_english():
    if not shutil.which("node") or not (FRONT / "node_modules/typescript").exists():
        pytest.skip("没有装前端的依赖")
    done = subprocess.run(["node", "scripts/i18n.mjs", "--check"], cwd=FRONT, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
