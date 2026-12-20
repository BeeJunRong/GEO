"""临时：验证 LLM 端点连通 + JSON 调用。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from geo.llm.client import LLMError, complete_json, probe  # noqa: E402

reach, note = probe()
print("probe:", reach, note)
if reach:
    try:
        out = complete_json("你是测试助手，只输出JSON。", '返回 {"ok": true, "echo": "hello"}')
        print("complete_json OK:", out)
    except LLMError as e:
        print("complete_json ERR:", str(e)[:300])