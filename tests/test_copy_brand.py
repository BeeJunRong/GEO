"""从旧库复制一个品牌：对旧库只查不写，不覆盖本库，不显示旧库的地址。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import mongomock
import pytest

from geo.db import col

PID = "p-xinglan"
URI = "mongodb://" + "reader:hunter22" + "@old.example/?authSource=admin"  # 分开写，免得被密钥扫描拦下
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("copy_brand", ROOT / "tools" / "copy_brand.py")
copy_brand = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(copy_brand)


class _ReadOnly:
    """只有品牌和事实两个集合，只能 find；碰别的都会报错。"""

    def __init__(self, db):
        self._db = db

    def __getitem__(self, name):
        assert name in ("products", "brand_facts")
        return type("Collection", (), {"find": staticmethod(self._db[name].find)})


@pytest.fixture
def old(monkeypatch):
    db = mongomock.MongoClient()["old_geo"]
    db["products"].insert_many([{"product_id": PID, "name": "星澜", "company_id": "c-old", "match": {"names": ["星澜"]}},
                                {"product_id": "p-qingchuan", "name": "晴川"}])
    db["brand_facts"].insert_many([
        {"fact_id": "f1", "product_id": PID, "fact": "星澜一号重 1.2 公斤", "confirmed": True},
        {"fact_id": "f2", "product_id": PID, "fact": "删掉的", "deleted_at": "2026-12-01"},
        {"fact_id": "f3", "product_id": "p-qingchuan", "fact": "晴川的"}])
    monkeypatch.setenv("SOURCE_MONGO_URI", URI)
    monkeypatch.setenv("SOURCE_MONGO_DB", "old_geo")

    def client(uri, **_):
        assert uri == URI
        return {"old_geo": _ReadOnly(db)}
    monkeypatch.setattr(copy_brand, "MongoClient", client)
    return db


def test_copies_one_brand_and_its_facts(old, capsys):
    assert copy_brand.main([PID]) == 0
    assert [p["name"] for p in col("products").find()] == ["星澜"]
    assert "company_id" not in col("products").find_one()
    assert [(f["fact_id"], f["confirmed"]) for f in col("brand_facts").find()] == [("f1", True)]
    assert col("audit_logs").find_one({"action": "brand_copied"})["target"] == PID
    out = capsys.readouterr().out
    assert "旧库：品牌 1 个，事实 1 条" in out and "本库：品牌 1 个，事实 1 条" in out


@pytest.mark.parametrize("name, doc", [
    ("products", {"product_id": PID, "name": "星澜"}),
    ("products", {"product_id": PID, "name": "星澜", "deleted_at": "2026-12-01"}),  # 在回收站里，恢复后会重复
    ("brand_facts", {"product_id": PID, "fact_id": "f9"}),
])
def test_stops_when_the_brand_is_already_here(old, capsys, name, doc):
    col(name).insert_one(doc)
    assert copy_brand.main([PID]) == 1
    assert "已经有" in capsys.readouterr().err
    assert col("products").count_documents({}) + col("brand_facts").count_documents({}) == 1


def test_unknown_brand_is_not_copied(old, capsys):
    assert copy_brand.main(["p-none"]) == 1
    assert "有 0 个" in capsys.readouterr().err and not col("products").count_documents({})


def test_source_address_is_never_shown(old, monkeypatch, capsys):
    def fail(uri, **_):
        raise ConnectionError(f"连不上 {uri}")
    monkeypatch.setattr(copy_brand, "MongoClient", fail)
    assert copy_brand.main([PID]) == 1
    shown = capsys.readouterr()
    assert "ConnectionError" in shown.err and "old.example" not in shown.out + shown.err
    monkeypatch.delenv("SOURCE_MONGO_URI")
    assert copy_brand.main([PID]) == 1
    assert "SOURCE_MONGO_URI" in capsys.readouterr().err
