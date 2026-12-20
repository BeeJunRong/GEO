"""临时：A 删除端点验证 + B embedding 模型探测。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import docx  # noqa: E402
import httpx  # noqa: E402

from geo.config import get_settings  # noqa: E402
from geo.db import col  # noqa: E402
from geo.ingest.store import import_document  # noqa: E402

s = get_settings()
hdr = {"Authorization": f"Bearer {s.llm_api_key}"}
try:
    with httpx.Client(base_url=s.llm_base_url, timeout=15, headers=hdr) as c:
        ids = [m.get("id") for m in c.get("/models").json().get("data", [])]
    print("models:", ids[:25])
    print("embedding models:", [i for i in ids if "embed" in (i or "").lower()])
except Exception as e:  # noqa: BLE001
    print("models err:", str(e)[:150])

tmp = Path(tempfile.gettempdir()) / "ab.docx"
d = docx.Document(); d.add_paragraph("测试条目 12345"); d.save(tmp)
imp = import_document(tmp, entity="测试实体")
doc_id = imp["doc_id"]
print("imported doc:", doc_id)

with httpx.Client(base_url="http://127.0.0.1:8010", timeout=15) as c:
    r = c.delete(f"/api/facts/documents/{doc_id}")
    print("del doc:", r.status_code, "| doc gone:", col("documents").find_one({"doc_id": doc_id}) is None,
          "| chunks gone:", col("doc_chunks").count_documents({"doc_id": doc_id}) == 0)
    f = col("brand_facts").find_one({"entity": "测试实体"})
    if f:
        r = c.delete(f"/api/facts/{f['fact_id']}")
        print("del fact:", r.status_code, "| fact gone:", col("brand_facts").find_one({"fact_id": f["fact_id"]}) is None)
col("brand_facts").delete_many({"entity": "测试实体"})
print("done")