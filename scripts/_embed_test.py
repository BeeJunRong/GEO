"""临时：测试本地 embedding 模型下载+编码（hf-mirror）。"""
import os
import sys

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src")) if False else None
from pathlib import Path  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))  # noqa: E402

from sentence_transformers import SentenceTransformer  # noqa: E402

m = SentenceTransformer("BAAI/bge-small-zh-v1.5")
a = m.encode(["华为手机 电池容量 5000mAh"], normalize_embeddings=True)
b = m.encode(["Mate 60 电池多大"], normalize_embeddings=True)
c = m.encode(["量子力学是什么"], normalize_embeddings=True)
print("dim:", a.shape)
print("sim(相关):", float((a @ b.T)[0][0]))
print("sim(无关):", float((a @ c.T)[0][0]))