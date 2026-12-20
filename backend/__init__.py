"""GEO Web 后端包。导入即把 src/ 加入 sys.path，供 routers 导入 geo。"""
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))