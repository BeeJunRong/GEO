"""矛盾复核队列：重新打分不重复进、结论沿用、没了就关掉；客户碰不到。品牌和回答全部虚构。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from geo.auth.passwords import hash_password
from geo.db import col
from geo.facts.store import add_fact, update_fact, update_triples, usable_facts
from geo.facts.versions import fact_marks
from geo.llm import client as llm_client
from geo.llm.client import LLMError
from geo.pipeline.run import _score_step
from geo.report import generator
from geo.report.client import generate_client_report
from geo.report.mistakes import client_html
from geo.scoring import extract
from geo.scoring.claims import _JUDGE_SYSTEM
from geo.scoring.persist import load_scoring_inputs, score_and_store
from geo.verify import queue

PID = "p-xl"
P = {"product_id": PID}
ME = {"username": "u-1", "user_id": "u-1", "role": "admin"}
ANSWER = "可以看看星澜。星澜精华售价 399 元，含 5% 烟酰胺。"
WRONG = {"category": "价格区间", "claim": "星澜精华售价 399 元", "span": "售价 399 元"}
RIGHT = {"category": "成分", "claim": "星澜精华含 5% 烟酰胺", "span": "含 5% 烟酰胺"}


@pytest.fixture(autouse=True)
def product():
    col("products").insert_many([{"product_id": PID, "name": "星澜"}, {"product_id": "p-other", "name": "云杉"}])


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _h(client: TestClient, role: str = "fact_reviewer", products: tuple[str, ...] = (PID,)) -> dict:
    name = f"u-{role}"
    col("users").delete_many({"username": name})
    col("users").insert_one({"user_id": name, "username": name, "role": role, "products": list(products),
                             "password_hash": hash_password("pw")})
    r = client.post("/api/auth/login", json={"username": name, "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def said(monkeypatch):
    """模型抽出来的说法，测试里直接指定。"""
    box = {"facts": [WRONG, RIGHT]}

    def extracted(*a, **k):
        if box["facts"] is None:
            raise LLMError("超时")
        return {"brands": ["星澜"], "facts": [dict(f) for f in box["facts"]]}
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://stub", "m", ""))
    monkeypatch.setattr(extract, "extract_from_answer", extracted)
    monkeypatch.setattr(extract, "ask_json", lambda *a, **k: {"category": "neutral", "basis": "星澜"})
    return box


@pytest.fixture
def model(monkeypatch):
    """从模型的原始输出走起：抽取回什么、对照资料时回什么，测试里直接指定。judge 是 None 表示那一步超时。"""
    box = {"brands": ["星澜"], "facts": [], "judge": {}}

    def ask(system, user, **kw):
        if system == extract._SYSTEM:
            return {"brands": box["brands"], "facts": [dict(f) for f in box["facts"]]}
        if system == _JUDGE_SYSTEM:
            if box["judge"] is None:
                llm_client._count_failure(slow=True)
                raise LLMError("超时")
            return box["judge"]
        return {"category": "neutral", "basis": "星澜"}
    monkeypatch.delenv("GEO_CLAIM_LLM", raising=False)
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://127.0.0.1/v1", "m", ""))
    monkeypatch.setattr(extract, "ask_json", ask)
    return box


@pytest.fixture
def facts():
    return [add_fact("星澜", t, k, "https://example.com/price", product_id=PID)["fact_id"]
            for t, k in (("星澜精华售价 299 元", "price"), ("星澜精华含 5% 烟酰胺", "spec"))]


def _snap(sid="s-1", answer=ANSWER, qid="q-1", platform="doubao", **kw):
    if not col("questions").find_one({"question_id": qid}):
        col("questions").insert_one({"question_id": qid, "text": "精华多少钱", "question_set_version": "formal",
                                     "product_id": PID, "frozen": True})
    col("eval_snapshots").replace_one({"_id": sid}, {
        "_id": sid, "question_id": qid, "question_set_version": "formal", "product_id": PID, "platform": platform,
        "collect_path": "c_web", "scoring_eligible": True, "is_sample": False, "model_or_product_version": "x",
        "raw_answer_full": answer, "collect_method": "t", "collect_round": 1, "repeat_idx": 1,
        "collected_at": datetime(2026, 5, 10), **kw}, upsert=True)
    return sid


def _score(sid="s-1"):
    word, entries, match = load_scoring_inputs(PID)
    return score_and_store(col("eval_snapshots").find_one({"_id": sid}), word, entries, brand_match=match)


def _status() -> list[tuple]:
    return [(e["span"], e["status"]) for e in queue.entries({"product_id": PID})]


def _only() -> dict:
    [e] = queue.entries({"product_id": PID})
    return e


# ---- 进队列 ----

def test_contradiction_enters_once_with_everything_needed(said, facts):
    _snap()
    doc = _score()
    _score()
    e = _only()
    assert (e["status"], e["decision"], e["error_type"], e["category"]) == ("pending", None, "factual", "价格区间")
    assert (e["question"], e["answer"], e["span"], e["claim"]) == ("精华多少钱", ANSWER, "售价 399 元", "星澜精华售价 399 元")
    assert (e["fact_id"], e["fact"], e["source_url"]) == (facts[0], "星澜精华售价 299 元", "https://example.com/price")
    assert (e["platform"], e["collect_round"], e["question_set_version"]) == ("doubao", 1, "formal")
    items = col("scores").find_one({"snapshot_id": "s-1"})["acc_items"]
    assert [i.get("review_id") for i in items] == [e["review_id"], None] == [i.get("review_id") for i in doc["acc_items"]]


def test_same_words_in_another_answer_are_another_item(said, facts):
    for sid in ("s-1", "s-2"):
        _snap(sid)
        _score(sid)
    assert len(queue.entries({"product_id": PID})) == 2


def test_two_claims_quoting_the_same_words_are_two_items(said, facts):
    """「售价都是 399 元」拆成两条说法，引用的原文一样：要分开看，不能一个结论管两条。"""
    update_fact(facts[0], {"fact": "星澜精华售价 299 元，星澜面霜售价 199 元"}, ME)
    said["facts"] = [{**WRONG, "claim": f"星澜{x}售价 399 元", "span": "售价都是 399 元"} for x in ("精华", "面霜")]
    _snap(answer="星澜精华和星澜面霜售价都是 399 元。")
    _score()
    rows = queue.entries({"product_id": PID})
    assert sorted(e["claim"] for e in rows) == ["星澜精华售价 399 元", "星澜面霜售价 399 元"]
    queue.decide(rows[0]["review_id"], "not_wrong", ME)
    assert sorted(e["status"] for e in queue.entries({"product_id": PID})) == ["done", "pending"]
    assert [bool(i["review_id"]) for i in _score()["acc_items"]] == [True, True]


def test_points_at_the_right_place_when_a_rival_says_the_same(said, facts):
    """竞品也写着「售价 399 元」时，要标出说我们的那一句。"""
    text = "云杉精华的售价 399 元。星澜精华售价 399 元，含烟酰胺。"
    _snap(answer=text)
    doc = _score()
    assert _only()["start"] == text.rindex("售价 399 元") == doc["acc_items"][0]["start"]


def test_two_claims_from_one_piece_never_quote_the_rival(model, facts):
    """「99 元 30ml」拆成售价和容量两条，竞品那行也是这几个字：队列和客户版引用的都得是说我们的那一行。"""
    add_fact("星澜", "星澜精华容量 50ml", "spec", "https://example.com/size", product_id=PID)
    ours, rival = "星澜精华：99 元 30ml。", "云杉精华：99 元 30ml。"
    model["facts"] = [{"category": c, "claim": f"星澜精华{x}", "span": "99 元 30ml"}
                      for c, x in (("价格区间", "售价 99 元"), ("主营产品线", "容量 30ml"))]
    for brands in (["星澜", "云杉"], []):       # 后一种是名单没测到，不知道谁是竞品
        for sid, answer in (("s-1", f"{ours}\n{rival}"), ("s-2", f"{rival}\n{ours}")):
            model["brands"] = brands
            _snap(sid, answer=answer)
            doc = _score(sid)
            assert [i["verdict"] for i in doc["acc_items"]] == ["contradicted"] * 2
            assert [i["start"] for i in doc["acc_items"]] == [answer.index(ours) + 5] * 2
    rows = queue.entries({"product_id": PID})
    assert len(rows) == 4 and {queue.sentence(e["answer"], e["span"], e["start"]) for e in rows} == {ours}
    for e in rows:
        queue.decide(e["review_id"], "said_wrong", ME)
    page = client_html(queue.entries({"product_id": PID}), True)
    assert ours in page and "云杉" not in page


def test_our_row_is_bold_and_the_rival_row_is_not(model, facts):
    """对比表里只有我们那一行加粗，模型抄片段时丢了星号，正好和竞品那行一字不差：引用的还得是我们那一行。"""
    ours, rival = "| 星澜精华 | **售价 399 元** | **30ml** |", "| 云杉精华 | 售价 399 元 | 30ml |"
    model["facts"] = [{**WRONG, "span": "售价 399 元 | 30ml"}]
    for brands in (["云杉", "星澜"], []):
        for sid, answer in (("s-1", f"{rival}\n{ours}"), ("s-2", f"{ours}\n{rival}")):
            model["brands"] = brands
            _snap(sid, answer=answer)
            [item] = _score(sid)["acc_items"]
            assert answer[item["start"]:].startswith(item["span"]) and item["start"] == answer.index("售价 399 元**")
    rows = queue.entries({"product_id": PID})
    assert len(rows) == 2 and all("星澜精华" in queue.sentence(e["answer"], e["span"], e["start"]) for e in rows)


# ---- 重新打分 ----

def test_closed_when_the_contradiction_is_gone(said, facts):
    _snap()
    _score()
    said["facts"] = [RIGHT]
    _score()
    assert _status() == [("售价 399 元", "closed")]
    said["facts"] = [WRONG]                                   # 又判出来了，重新打开
    _score()
    assert _status() == [("售价 399 元", "pending")]


def test_failed_extraction_does_not_close_anything(said, facts):
    _snap()
    _score()
    said["facts"] = None                                      # 模型超时：没测到，不等于没有矛盾
    assert _score()["acc_status"] == "unavailable"
    assert _status() == [("售价 399 元", "pending")]


def test_result_is_kept_when_the_model_drops_markdown(model, facts):
    """回答是表格。第二次打分时模型抄片段丢了 ** 和 |：还是那一条，人工结论照旧算数。"""
    _snap(answer="星澜精华怎么样：\n| **售价** | **399 元** |\n| **成分** | **5% 烟酰胺** |")
    model["facts"] = [{**WRONG, "span": "**售价** | **399 元**"}]
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    model["facts"] = [{**WRONG, "span": "售价 399 元"}]
    assert _score()["acc_status"] == "ok"
    assert (_only()["status"], _only()["current"]) == ("done", True)
    model["facts"] = [{**WRONG, "span": "价格是 399"}]            # 一条都对不上原文：没有测到，不等于没说错
    assert _score()["acc_status"] == "unavailable"
    assert (_only()["status"], _only()["current"]) == ("done", True)


KITCHEN = "可以看看星澜。星澜咖啡机适合小户型厨房。"


@pytest.fixture
def kitchen(model):
    """一条由模型判出来的矛盾，人工已经确认说错了。返回加别名触发重新打分的函数。"""
    fact = add_fact("星澜", "星澜咖啡机机身很宽，只推荐大户型厨房使用", "feature", "https://example.com/size", product_id=PID)
    model["facts"] = [{"category": "功效宣称", "claim": "星澜咖啡机适合小户型厨房", "span": "适合小户型厨房"}]
    model["judge"] = {"basis": "只推荐大户型厨房使用", "verdict": "contradicted", "error_type": "factual"}
    model["fact_id"] = fact["fact_id"]
    _snap(answer=KITCHEN)
    _score()
    assert _only()["method"] == "llm"
    queue.decide(_only()["review_id"], "said_wrong", ME)

    def rescore(**match):
        col("products").update_one({"product_id": PID}, {"$set": {"match": {"names": ["星澜"], "aliases": ["XINGLAN"], **match}}})
        assert _score_step("formal", "doubao", PID)["scored"] == 1
        return col("scores").find_one({"snapshot_id": "s-1"})
    return rescore


@pytest.mark.parametrize("why", ["没交给模型", "模型超时", "模型回的不能用"])
def test_confirmed_mistake_stays_when_it_was_not_judged_again(model, kitchen, monkeypatch, why):
    """重新打分时这条说法没有真正判过：人工确认过的不能关掉，客户版也不能写成「没有」。"""
    if why == "没交给模型":
        monkeypatch.setenv("GEO_CLAIM_LLM", "off")
    model["judge"] = None if why == "模型超时" else {"verdict": "说不好"}
    doc = kitchen()
    assert doc["acc_status"] == ("unavailable" if why == "模型超时" else "ok")
    assert (_only()["status"], _only()["current"]) == ("done", True)
    page = client_html(queue.entries({"product_id": PID}), True)
    assert "星澜咖啡机适合小户型厨房。" in page and "没有人工确认说错的内容" not in page


def test_pending_mistake_stays_when_it_was_not_judged_again(kitchen, monkeypatch):
    col("review_queue").update_one({}, {"$set": {"decision": None}})
    monkeypatch.setenv("GEO_CLAIM_LLM", "off")
    kitchen()
    assert _only()["status"] == "pending"


def test_confirmed_mistake_stays_when_the_model_did_not_list_it(said, facts):
    """抽取每次不完全一样，这次漏列了：回答和事实都没变，人确认过说错的照旧算数。没复核过的照旧关掉。"""
    for result, current in (("said_wrong", True), ("not_wrong", False)):
        _snap()
        _score()
        queue.decide(_only()["review_id"], result, ME)
        said["facts"] = [RIGHT]
        _score()
        assert (_only()["status"], _only()["current"]) == ("done", current)
        said["facts"] = [WRONG, RIGHT]


def test_confirmed_mistake_is_not_listed_twice_when_the_fragment_grows(said, facts):
    """这次取的原文片段长了一点，还是判为矛盾：同一句话只算一条，人工结论跟着走。"""
    _snap()
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    said["facts"] = [{**WRONG, "span": "星澜精华售价 399 元"}, RIGHT]
    _score()
    assert (_only()["span"], _only()["status"], _only()["current"]) == ("星澜精华售价 399 元", "done", True)


def test_longer_fragment_judged_otherwise_closes_the_confirmed_one(model, kitchen):
    """片段长了一点，模型这次真的判了、不是矛盾：这算重新判过，照旧关掉。"""
    model["facts"] = [{**model["facts"][0], "span": "星澜咖啡机适合小户型厨房"}]
    model["judge"] = {"basis": "", "verdict": "unverified", "error_type": None}
    kitchen()
    assert _only()["current"] is False


def test_confirmed_mistake_stays_when_only_its_neighbour_was_listed(said, facts):
    """同一段原文里有两条说法，这次只列了另一条：确认过的那条没有重新判，要留着。"""
    span = "星澜精华售价 399 元，星澜面霜售价 88 元"
    wrong = {"category": "价格区间", "claim": "星澜精华售价 399 元", "span": span}
    _snap(answer=f"可以看看星澜。{span}。")
    said["facts"] = [wrong]
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    said["facts"] = [{**wrong, "claim": "星澜面霜售价 88 元"}]
    assert [i["verdict"] for i in _score()["acc_items"]] == ["unverified"]
    assert _only()["current"] is True


def test_confirmed_mistake_stays_when_only_the_wording_changed(model, kitchen):
    """模型每次抽出来的话不完全一样。同一处还是矛盾：确认过的照旧给客户看，换了说法的那条等人看；都确认了也只列一次。"""
    model["facts"] = [{**model["facts"][0], "claim": "星澜咖啡机适合小户型的厨房", "span": "星澜咖啡机适合小户型厨房"}]
    kitchen()
    rows = queue.entries({"product_id": PID})
    assert sorted((e["status"], e["current"]) for e in rows) == [("done", True), ("pending", True)]
    assert "星澜咖啡机适合小户型厨房。" in client_html(rows, True)
    queue.decide(next(e["review_id"] for e in rows if e["status"] == "pending"), "said_wrong", ME)
    page = client_html(queue.entries({"product_id": PID}), True)
    assert page.count("星澜咖啡机适合小户型厨房。") == 1 and "个回答这么说" not in page


def test_confirmed_mistake_survives_the_rule_upgrade(model, kitchen, monkeypatch, tmp_path):
    """从升级到客户版走一遍：旧规则的分数重打，先碰上模型超时，恢复后说法又换了几个字，最后才真的改判。"""
    monkeypatch.setattr(generator, "REPORT_DIR", tmp_path)

    def report():
        run = generate_client_report("formal", "doubao", product_id=PID)
        page = open(run["html_path"], encoding="utf-8").read()
        return "星澜咖啡机适合小户型厨房。" in page, "没有人工确认说错的内容" in page, run["unreviewed"]
    listed = (True, False, 0)
    assert report() == listed
    col("scores").update_one({}, {"$set": {"rule_version": "r4.6"}})
    old, model["judge"] = model["judge"], None
    assert _score_step("formal", "doubao", PID)["scored"] == 1 and report() == listed
    model["judge"], model["facts"] = old, [{**model["facts"][0], "claim": "星澜咖啡机适合小户型的厨房"}]
    assert [_score_step("formal", "doubao", PID)["scored"] for _ in range(2)] == [1, 0]
    assert report() == (True, False, 1)                       # 换了说法的那条还没人看
    model["facts"][0]["claim"] = "星澜咖啡机适合小户型厨房"
    model["judge"] = {"basis": "", "verdict": "unverified", "error_type": None}
    kitchen()
    assert report() == (False, True, 0)


def test_confirmed_mistake_stays_when_another_fact_contradicts_it(model, kitchen):
    """这次对照的是另一条资料，结果还是矛盾：不是改判。"""
    add_fact("星澜", "星澜咖啡机机身太大，小户型厨房放不下", "feature", "https://example.com/size", product_id=PID)
    model["judge"] = {**model["judge"], "basis": "小户型厨房放不下"}
    kitchen()
    assert sorted((e["status"], e["current"]) for e in queue.entries({"product_id": PID})) == [("done", True), ("pending", True)]


def test_same_claim_in_another_category_is_the_same_item(model, kitchen):
    """分类说明改过，同一条说法可能换了类别：还是矛盾的沿用人工结论；判下来不是矛盾的照旧关掉。"""
    model["facts"] = [{**model["facts"][0], "category": "主营产品线"}]
    kitchen()
    assert (_only()["category"], _only()["status"], _only()["current"]) == ("主营产品线", "done", True)
    model["facts"] = [{**model["facts"][0], "category": "功效宣称"}]
    model["judge"] = {"basis": "", "verdict": "unverified", "error_type": None}
    kitchen(aliases=["XL-CAFE"])
    assert _only()["current"] is False


def test_fragments_that_only_overlap_are_the_same_place(model, facts):
    """两次取的片段错开一截，谁也不包含谁：还是同一处。"""
    _snap()
    model["facts"] = [{**WRONG, "span": "星澜精华售价 399 元"}]
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    model["facts"] = [{**WRONG, "span": "售价 399 元，含 5% 烟酰胺"}]
    _score()
    assert (_only()["status"], _only()["current"]) == ("done", True)


def test_neighbour_backed_by_the_same_fact_does_not_close_it(model, facts):
    """一条资料写了两款的价格。这次只列了说对的那一款：确认过说错的那款没有重新判，要留着。"""
    update_fact(facts[0], {"fact": "星澜精华售价 299 元，星澜面霜售价 399 元"}, ME)
    _snap(answer="星澜精华和星澜面霜售价都是 399 元。")
    model["facts"] = [{**WRONG, "claim": f"星澜{x}售价 399 元", "span": "售价都是 399 元"} for x in ("精华", "面霜")]
    assert [i["verdict"] for i in _score()["acc_items"]] == ["contradicted", "supported"]
    queue.decide(_only()["review_id"], "said_wrong", ME)
    model["facts"] = model["facts"][1:]
    assert [i["verdict"] for i in _score()["acc_items"]] == ["supported"]
    assert _only()["current"] is True


def test_confirmed_fragment_stays_when_it_is_no_longer_judged(model, facts):
    """以前拿「售价 399 元」这种片段直接判过、人也确认了。现在没说是谁的片段不判，不等于改判。"""
    _snap()
    model["facts"] = [WRONG]
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    col("review_queue").update_one({}, {"$set": {"claim": "售价 399 元"}})
    model["facts"] = [{**WRONG, "claim": ""}]
    assert [i["verdict"] for i in _score()["acc_items"]] == ["unverified"]
    assert _only()["current"] is True


def test_pending_mistake_stays_when_the_switch_is_off_and_a_neighbour_was_judged(model, kitchen, monkeypatch):
    """开关关了，这次又只列了旁边规则能判的那条：模型判过的这条没有问，不能关。"""
    add_fact("星澜", "星澜咖啡机适合一人使用", "feature", "https://example.com/size", product_id=PID)
    col("review_queue").update_one({}, {"$set": {"decision": None}})
    col("eval_snapshots").update_one({}, {"$set": {"raw_answer_full": KITCHEN[:-1] + "，适合一人使用。"}})
    monkeypatch.setenv("GEO_CLAIM_LLM", "off")
    model["facts"] = [{**model["facts"][0], "claim": "星澜咖啡机适合一人使用", "span": "适合小户型厨房，适合一人使用"}]
    assert [i["method"] for i in kitchen()["acc_items"]] == ["rule"]
    assert _only()["status"] == "pending"


def test_closed_when_the_model_did_judge_it_again(model, kitchen):
    model["judge"] = {"basis": "", "verdict": "unverified", "error_type": None}
    kitchen()
    assert (_only()["status"], _only()["current"]) == ("done", False)


def test_kept_mistake_is_dropped_once_its_fact_changes(kitchen, monkeypatch, model):
    """没重新判的那条还开着，它对的事实改了也要触发重新打分，不能一直停在「等重新打分」。"""
    monkeypatch.setenv("GEO_CLAIM_LLM", "off")
    kitchen()
    update_fact(model["fact_id"], {"fact": "星澜咖啡机适合所有户型"}, ME)
    assert _score_step("formal", "doubao", PID)["scored"] == 1
    assert (_only()["status"], _only()["current"]) == ("done", False)


def test_kept_mistake_is_dropped_when_it_is_not_about_us(kitchen, monkeypatch):
    """加了剔除词以后，这个回答说的已经不是我们。"""
    monkeypatch.setenv("GEO_CLAIM_LLM", "off")
    kitchen(exclude=["看看星澜", "星澜咖啡机"])
    assert _only()["current"] is False


def test_confirmed_mistake_stays_when_the_fragment_names_nobody(model, facts):
    """模型这次把数字写错，只能退回「售价 399 元」，没说是谁就没有判：确认过的那条要留着。"""
    _snap()
    model["facts"] = [WRONG]
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    model["facts"] = [{**WRONG, "claim": "星澜精华售价 398 元"}]
    assert [i["verdict"] for i in _score()["acc_items"]] == ["unverified"]
    assert (_only()["status"], _only()["current"]) == ("done", True)


def test_human_result_is_kept_when_nothing_changed(said, facts):
    _snap()
    _score()
    queue.decide(_only()["review_id"], "not_wrong", ME, note="活动套装价")
    _score()
    e = _only()
    assert (e["status"], e["decision"]["result"], e["decision"]["by"], e["decision"]["note"]) == ("done", "not_wrong", "u-1", "活动套装价")


def test_result_is_not_carried_over_to_a_different_claim(said, facts):
    """原文是同一段，抽出来的说法换了产品，旧结论不能沿用；只是换了个说法的，沿用。"""
    update_fact(facts[0], {"fact": "星澜精华售价 299 元，星澜面霜售价 199 元"}, ME)
    _snap()
    _score()
    queue.decide(_only()["review_id"], "not_wrong", ME)
    said["facts"] = [{**WRONG, "claim": "星澜精华的价格是 399 元"}]
    _score()
    assert _status() == [("售价 399 元", "done")]
    said["facts"] = [{**WRONG, "claim": "星澜面霜售价 399 元"}]
    _score()
    now = {e["claim"]: (e["status"], e["current"]) for e in queue.entries({"product_id": PID})}
    assert now["星澜面霜售价 399 元"] == ("pending", True) and ("done", False) in now.values()


def test_changed_fact_needs_a_new_look(said, facts):
    _snap()
    _score()
    queue.decide(_only()["review_id"], "said_wrong", ME)
    update_fact(facts[0], {"fact": "星澜精华售价 199 元"}, ME)
    assert not _only()["current"]                             # 还没重新打分，但旧结论已经不能给客户看
    _score()
    by_fact = {e["fact"]: (e["status"], e["current"]) for e in queue.entries({"product_id": PID})}
    assert by_fact == {"星澜精华售价 299 元": ("done", False), "星澜精华售价 199 元": ("pending", True)}


def test_pending_item_waits_when_its_fact_changed(said, facts):
    _snap()
    _score()
    update_fact(facts[0], {"fact": "星澜精华售价 199 元"}, ME)
    assert _status() == [("售价 399 元", "waiting")]
    with pytest.raises(queue.NotReviewable):
        queue.decide(_only()["review_id"], "said_wrong", ME)


def test_answer_collected_again(said, facts):
    """重新采集后回答变了、又没抽出说法：队列里那句话已经不在回答里。"""
    _snap()
    _score()
    said["facts"] = None
    _snap(answer="可以看看星澜，价格适中。")
    _score()
    assert _status() == [("售价 399 元", "waiting")]


def test_deleted_question_is_left_out(said, facts):
    _snap()
    _score()
    col("questions").update_one({}, {"$set": {"deleted_at": datetime.now(timezone.utc)}})
    assert queue.entries({"product_id": PID}) == []


# ---- 事实改了，引用它的回答要重新打分 ----

def test_answers_citing_a_changed_fact_are_scored_again(said, facts):
    _snap()
    _snap("s-2", answer="星澜精华不错。", qid="q-2")
    assert _score_step("formal", "doubao", PID)["scored"] == 2
    assert _score_step("formal", "doubao", PID)["scored"] == 0
    said["facts"] = [WRONG]
    update_fact(facts[0], {"source_url": "https://example.com/new"}, ME)
    assert _score_step("formal", "doubao", PID)["scored"] == 0         # 只改来源，结论不会变
    row = usable_facts(PID)[0]["triples"][0]
    update_triples(facts[0], [{**row, "valid_to": "2026-04-30"}], ME)
    assert _score_step("formal", "doubao", PID)["scored"] == 2
    assert {s for _, s in _status()} == {"closed"}                      # 价格过期、没有新价格：查不到
    col("brand_facts").update_one({"fact_id": facts[0]}, {"$set": {"resolved_by": "f-x"}})
    assert _score_step("formal", "doubao", PID)["scored"] == 0


def test_removed_fact_also_triggers(said, facts):
    _snap()
    _score_step("formal", "doubao", PID)
    col("brand_facts").update_one({"fact_id": facts[0]}, {"$set": {"resolved_by": "f-x"}})
    assert _score_step("formal", "doubao", PID)["scored"] == 1 and _status() == [("售价 399 元", "closed")]
    assert facts[0] not in fact_marks(usable_facts(PID))


# ---- 接口 ----

def test_review_through_the_api(client, said, facts):
    _snap()
    _score()
    h = _h(client)
    r = client.get("/api/verify", headers=h, params=P).json()
    assert r["counts"] == {"pending": 1, "waiting": 0, "done": 0, "closed": 0}
    [item] = r["items"]
    assert item["platform_label"] and item["answer"] == ANSWER and "_id" not in item
    r = client.post(f"/api/verify/{item['review_id']}", headers=h,
                    json={"result": "said_wrong", "error_type": "outdated", "note": "去年的价格"})
    assert r.status_code == 200, r.text
    assert client.get("/api/verify", headers=h, params=P).json()["items"] == []
    [done] = client.get("/api/verify", headers=h, params={**P, "status": "done"}).json()["items"]
    assert done["decision"] | {"at": None} == {"result": "said_wrong", "error_type": "outdated", "note": "去年的价格",
                                               "by": "u-fact_reviewer", "at": None}
    log = col("audit_logs").find_one({"action": "contradiction_reviewed", "target": item["review_id"]})
    assert log["detail"]["result"] == "said_wrong" and log["actor"]["username"] == "u-fact_reviewer"
    # 点错了可以改
    assert client.post(f"/api/verify/{item['review_id']}", headers=h, json={"result": "fact_wrong"}).status_code == 200
    assert _only()["decision"]["result"] == "fact_wrong" and _only()["decision"]["error_type"] is None


def test_bad_requests(client, said, facts):
    _snap()
    _score()
    h, rid = _h(client), _only()["review_id"]
    assert client.post(f"/api/verify/{rid}", headers=h, json={"result": "maybe"}).status_code == 422
    assert client.post(f"/api/verify/{rid}", headers=h, json={"result": "said_wrong", "error_type": "x"}).status_code == 422
    assert client.post("/api/verify/rq-none", headers=h, json={"result": "said_wrong"}).status_code == 404
    assert client.get("/api/verify", headers=h, params={**P, "status": "x"}).status_code == 422
    said["facts"] = [RIGHT]
    _score()
    assert client.post(f"/api/verify/{rid}", headers=h, json={"result": "said_wrong"}).status_code == 409


def test_only_reviewers_and_admin(client, said, facts):
    _snap()
    _score()
    rid = _only()["review_id"]
    for role, want in (("admin", 200), ("fact_reviewer", 200), ("operator", 403), ("annotator", 403), ("editor", 403), ("client", 403)):
        h = _h(client, role)
        assert client.get("/api/verify", headers=h, params=P).status_code == want, role
        assert client.post(f"/api/verify/{rid}", headers=h, json={"result": "said_wrong"}).status_code == want, role
    other = _h(client, products=("p-other",))
    assert client.get("/api/verify", headers=other, params=P).status_code == 403
    assert client.post(f"/api/verify/{rid}", headers=other, json={"result": "said_wrong"}).status_code == 403


def test_deleting_the_product_takes_the_queue_along(client, said, facts):
    _snap()
    _score()
    admin = _h(client, "admin")
    client.delete(f"/api/products/{PID}", headers=admin)
    assert col("review_queue").count_documents({"deleted_at": None}) == 0
    client.delete(f"/api/products/{PID}?confirm=true", headers=admin)
    assert col("review_queue").count_documents({}) == 0


def test_restoring_the_product_brings_the_results_back(client, said, facts):
    _snap()
    _snap("s-2")
    for sid in ("s-1", "s-2"):
        _score(sid)
    queue.decide(queue.entries({"product_id": PID})[0]["review_id"], "said_wrong", ME)
    admin = _h(client, "admin")
    client.delete(f"/api/products/{PID}", headers=admin)
    assert client.get("/api/verify", headers=admin, params=P).status_code == 404
    r = client.post("/api/trash/restore", headers=admin, json={"kind": "product", "id": PID, "product_id": PID})
    assert r.status_code == 200, r.text
    assert sorted(e["status"] for e in queue.entries({"product_id": PID})) == ["done", "pending"]
