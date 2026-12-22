"""事实库：修改留旧版、已审保留、固定版本。品牌和事实全部虚构。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.facts.store import add_fact
from geo.utils.product_match import BASELINE_PRODUCT_ID

PID = "p-xl"
P = {"product_id": PID}


@pytest.fixture
def client():
    with TestClient(app) as c:
        col("products").insert_many([{"product_id": PID, "name": "星澜"}, {"product_id": "p-other", "name": "云杉"}])
        yield c


def _h(client: TestClient, role: str = "fact_reviewer", products: tuple[str, ...] = (PID,)) -> dict:
    name = f"u-{role}"
    col("users").delete_many({"username": name})
    col("users").insert_one({"user_id": name, "username": name, "role": role, "products": list(products),
                             "password_hash": hash_password("pw")})
    r = client.post("/api/auth/login", json={"username": name, "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _fact(text: str = "精华容量 30ml", kind: str = "spec", pid: str = PID) -> str:
    return add_fact("星澜", text, kind, "https://example.com/a", product_id=pid)["fact_id"]


def _get(fid: str) -> dict:
    return col("brand_facts").find_one({"fact_id": fid})


# ---- 修改 ----

def test_edit_keeps_old_version(client):
    fid, h = _fact(), _h(client)
    r = client.put(f"/api/facts/{fid}", headers=h, json={"fact": "精华容量 50ml"})
    assert r.status_code == 200, r.text
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "精华容量 40ml", "source_url": "https://example.com/b"})

    now = _get(fid)
    assert (now["fact"], now["source_url"]) == ("精华容量 40ml", "https://example.com/b")
    assert now["fact_type"] == "spec" and now["product_id"] == PID  # 没提交的字段不动
    hist = client.get(f"/api/facts/{fid}/history", headers=h).json()
    assert [x["fact"]["fact"] for x in hist] == ["精华容量 50ml", "精华容量 30ml"]  # 新的在前
    assert hist[0]["by"] == "u-fact_reviewer" and hist[0]["at"]
    assert col("audit_logs").count_documents({"action": "fact_edited", "target": fid}) == 2


def test_edit_counts_as_reviewed(client):
    fid = _fact()
    client.put(f"/api/facts/{fid}", headers=_h(client), json={"fact": "精华容量 50ml"})
    f = _get(fid)
    assert f["confirmed"] is True
    assert (f["reviewed"]["by"], f["reviewed"]["kind"], f["reviewed"]["decision"]) == ("u-fact_reviewer", "human", "edited")


def test_edit_without_change_leaves_no_history(client):
    fid = _fact()
    assert client.put(f"/api/facts/{fid}", headers=_h(client), json={"fact": "精华容量 30ml"}).status_code == 200
    assert col("fact_history").count_documents({}) == 0


def test_saving_the_edit_form_unchanged_leaves_no_history(client):
    """页面上点「修改」再点「保存」，会把全部字段都交上来。"""
    fid = _fact()
    form = {"fact": "精华容量 30ml", "fact_type": "spec", "source_url": "https://example.com/a", "products": [""],
            "product_list_complete": False}
    r = client.put(f"/api/facts/{fid}", headers=_h(client), json=form)
    assert r.status_code == 200 and "reviewed" not in r.json() and col("fact_history").count_documents({}) == 0
    client.put(f"/api/facts/{fid}", headers=_h(client), json={**form, "fact": "精华容量 50ml"})
    assert col("audit_logs").find_one({"action": "fact_edited"})["detail"] == {"fields": ["fact"]}


def test_edit_fact_from_before_products_existed(client):
    """早期的事实没有 product_id，页面上归在基线产品下，也要能改。"""
    col("products").insert_one({"product_id": BASELINE_PRODUCT_ID, "name": "云杉"})
    col("brand_facts").insert_one({"fact_id": "f-old", "entity": "云杉", "fact": "容量 10ml", "fact_type": "spec",
                                   "source_url": "https://example.com/a"})
    r = client.put("/api/facts/f-old", headers=_h(client, "admin"), json={"fact": "容量 20ml"})
    assert r.status_code == 200 and r.json()["labels_to_review"] == 0


@pytest.mark.parametrize("body", [{"fact": "  "}, {"source_url": ""}, {"fact_type": "别的"}, {"fact": None}])
def test_edit_rejects_bad_content(client, body):
    fid = _fact()
    assert client.put(f"/api/facts/{fid}", headers=_h(client), json=body).status_code == 422
    assert _get(fid)["fact"] == "精华容量 30ml" and col("fact_history").count_documents({}) == 0


def test_edit_rejects_duplicate_of_another_fact(client):
    fid = _fact()
    _fact("精华容量 50ml")
    assert client.put(f"/api/facts/{fid}", headers=_h(client), json={"fact": "精华容量 50ml"}).status_code == 409
    assert _get(fid)["fact"] == "精华容量 30ml"


def test_edit_rechecks_conflict(client):
    _fact("售价 299 元", "price")
    fid = _fact("售价 299 元起", "price")
    h = _h(client)
    assert _get(fid)["conflict_flag"] is False
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "售价 399 元"})
    assert _get(fid)["conflict_flag"] is True
    # 人看过、确定要留下，就不再标冲突
    client.post(f"/api/facts/{fid}/review", headers=h)
    assert _get(fid)["conflict_flag"] is False


def test_product_list_can_be_marked_complete(client):
    fid = _fact("产品有精华、面霜", "claim")
    r = client.put(f"/api/facts/{fid}", headers=_h(client),
                   json={"products": ["精华", " 面霜 ", ""], "product_list_complete": True})
    assert r.status_code == 200, r.text
    assert _get(fid)["products"] == ["精华", "面霜"] and _get(fid)["product_list_complete"] is True


def test_complete_list_needs_products(client):
    fid = _fact("产品有精华、面霜", "claim")
    r = client.put(f"/api/facts/{fid}", headers=_h(client), json={"product_list_complete": True})
    assert r.status_code == 422


# ---- 已审，保留 ----

def test_review_keeps_and_confirms(client):
    fid = _fact()
    col("brand_facts").update_one({"fact_id": fid}, {"$set": {"confirmed": False}})
    assert client.post(f"/api/facts/{fid}/review", headers=_h(client)).status_code == 200
    f = _get(fid)
    assert f["confirmed"] is True and f["reviewed"]["decision"] == "keep" and f["reviewed"]["kind"] == "human"
    assert f["reviewed"]["at"] and col("audit_logs").count_documents({"action": "fact_reviewed", "target": fid}) == 1


# ---- 页面没刷新，那条已经被别人删了 ----

def _everything() -> dict:
    return {c: list(col(c).find()) for c in ("brand_facts", "documents", "doc_chunks", "fact_history", "audit_logs")}


@pytest.mark.parametrize("gone", ["deleted", "never_existed"])
@pytest.mark.parametrize("method,path", [
    ("POST", "/{gone}/confirm"), ("POST", "/{gone}/review"), ("POST", "/conflict?fact_id={gone}"),
    ("POST", "/resolve?fact_id={other}&keep_id={gone}"), ("POST", "/resolve?fact_id={gone}&keep_id={other}"),
    ("PUT", "/{gone}"), ("PUT", "/{gone}/triples"), ("DELETE", "/{gone}")])
def test_acting_on_a_deleted_fact_changes_nothing(client, method, path, gone):
    h = _h(client)
    a, b = _fact("精华售价 299 元", "price"), _fact("精华售价 399 元", "price")
    client.delete(f"/api/facts/{a}", headers=h)
    before = _everything()
    r = client.request(method, "/api/facts" + path.format(gone=a if gone == "deleted" else "f-none", other=b), headers=h,
                       json={"triples": None} if path.endswith("triples") else {"fact": "精华售价 199 元"} if method == "PUT" else None)
    assert r.status_code == 404 and "已经删除" in r.json()["detail"], r.text
    assert _everything() == before


def test_a_fact_cannot_be_settled_against_itself(client):
    """两个编号填成同一条，会把它自己判为不能用。"""
    fid = _fact()
    before = _everything()
    r = client.post(f"/api/facts/resolve?fact_id={fid}&keep_id={fid}", headers=_h(client))
    assert r.status_code == 422 and _everything() == before


def test_deleting_a_document_twice_does_not_take_a_restored_fact(client):
    """单独删过的事实可以在文档删掉以后恢复，旧页面上再点一次删除文档，不能把它又带走。"""
    h, admin = _h(client), _h(client, "admin")
    col("documents").insert_one({"doc_id": "doc-1", "product_id": PID, "filename": "说明.docx"})
    fid = _fact()
    col("brand_facts").update_one({"fact_id": fid}, {"$set": {"doc_id": "doc-1"}})
    client.delete(f"/api/facts/{fid}", headers=h)
    assert client.delete("/api/facts/documents/doc-1", headers=h).json()["ok"] is True
    assert client.post("/api/trash/restore", headers=admin, json={"kind": "fact", "id": fid, **P}).status_code == 200
    before = _everything()
    assert client.delete("/api/facts/documents/doc-1", headers=h).status_code == 404
    assert _everything() == before


# ---- 固定版本 ----

def _save(client, h, **params) -> dict:
    r = client.post("/api/facts/versions", headers=h, params={**P, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_version_does_not_change_when_facts_change(client):
    fid, h = _fact(), _h(client)
    _fact("容量没确认 10ml")
    col("brand_facts").update_one({"fact": "容量没确认 10ml"}, {"$set": {"confirmed": False}})
    v = _save(client, h)
    assert v["version_id"].startswith("fv-") and v["count"] == 1  # 没确认的不进版本
    assert v["unreviewed"] == 1

    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "精华容量 50ml"})
    client.delete(f"/api/facts/{fid}", headers=h)
    got = client.get(f"/api/facts/versions/{v['version_id']}", headers=h).json()
    assert [f["fact"] for f in got["facts"]] == ["精华容量 30ml"]
    assert got["created_by"] == "u-fact_reviewer" and len(got["sha256"]) == 64 and "_id" not in got["facts"][0]


def test_same_content_reuses_version(client):
    fid, h = _fact(), _h(client)
    first = _save(client, h)
    again = _save(client, h)
    assert again["version_id"] == first["version_id"] and again["reused"] is True
    client.put(f"/api/facts/{fid}", headers=h, json={"fact": "精华容量 50ml"})
    changed = _save(client, h)
    assert changed["version_id"] != first["version_id"]
    rows = client.get("/api/facts/versions", headers=h, params=P).json()
    assert [r["version_id"] for r in rows] == [changed["version_id"], first["version_id"]]  # 新的在前
    assert "facts" not in rows[0] and rows[0]["count"] == 1


def test_version_needs_facts(client):
    assert client.post("/api/facts/versions", headers=_h(client), params=P).status_code == 422
    assert col("fact_versions").count_documents({}) == 0


# ---- 权限 ----

def test_permissions(client):
    fid = _fact()
    vid = _save(client, _h(client))["version_id"]
    for role in ("operator", "annotator", "editor", "client"):
        h = _h(client, role)
        assert client.put(f"/api/facts/{fid}", headers=h, json={"fact": "x"}).status_code == 403
        assert client.post(f"/api/facts/{fid}/review", headers=h).status_code == 403
        assert client.post("/api/facts/versions", headers=h, params=P).status_code == 403
        seen = 403 if role == "client" else 200
        assert client.get("/api/facts/versions", headers=h, params=P).status_code == seen
        assert client.get(f"/api/facts/versions/{vid}", headers=h).status_code == seen
        assert client.get(f"/api/facts/{fid}/history", headers=h).status_code == seen


def test_other_brand_and_unknown_id(client):
    fid = _fact()
    vid = _save(client, _h(client))["version_id"]
    other = _h(client, products=("p-other",))
    assert client.put(f"/api/facts/{fid}", headers=other, json={"fact": "x"}).status_code == 403
    assert client.post(f"/api/facts/{fid}/review", headers=other).status_code == 403
    assert client.get(f"/api/facts/{fid}/history", headers=other).status_code == 403
    assert client.get(f"/api/facts/versions/{vid}", headers=other).status_code == 403
    assert client.get("/api/facts/versions", headers=other, params=P).status_code == 403
    h = _h(client)
    assert client.put("/api/facts/f-none", headers=h, json={"fact": "x"}).status_code == 404
    assert client.post("/api/facts/f-none/review", headers=h).status_code == 404
    assert client.get("/api/facts/versions/fv-none", headers=h).status_code == 404
    client.delete(f"/api/facts/{fid}", headers=h)
    assert client.put(f"/api/facts/{fid}", headers=h, json={"fact": "x"}).status_code == 404  # 删掉的不能改


def test_product_delete_and_purge_cover_history_and_versions(client):
    fid = _fact()
    client.put(f"/api/facts/{fid}", headers=_h(client), json={"fact": "精华容量 50ml"})
    _save(client, _h(client))
    admin = _h(client, "admin")
    assert client.delete(f"/api/products/{PID}", headers=admin).status_code == 200
    assert col("fact_versions").count_documents({"deleted_at": None}) == 0
    client.delete(f"/api/products/{PID}?confirm=true", headers=admin)
    assert col("fact_versions").count_documents({}) == col("fact_history").count_documents({}) == 0
