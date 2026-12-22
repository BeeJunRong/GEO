"""三步抽取：规则先筛句子，再挑句、换掉代词、拆成单条。模型全部用假的，数据全部虚构。"""
from __future__ import annotations

import json

import httpx
import pytest

from geo.llm import client as llm_client
from geo.llm.client import LLMError
from geo.scoring import extract, r4
from geo.scoring.extract_steps import DECOMPOSE, RESOLVE, SELECT, candidates, claim_mode, extract_claims

BRAND, PRODUCTS = ["甲", "JIA"], ["甲精华", "星云面霜"]
ANSWER = "国货护肤品牌很多。甲精华售价 299 元。它含 5% 烟酰胺。整体口碑不错。乙精华售价 500 元。"


class Fake:
    """按步骤回话的假模型。值可以是一个回答，也可以是一串回答（用完后重复最后一个），异常就抛出。"""

    def __init__(self, select=None, resolve=None, decompose=None):
        self.script = {SELECT: select, RESOLVE: resolve, DECOMPOSE: decompose}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system, user, temperature=0.2):
        n = sum(s == system for s, _ in self.calls)
        self.calls.append((system, user))
        out = self.script[system]
        if isinstance(out, list):
            out = out[min(n, len(out) - 1)]
        if isinstance(out, Exception):
            raise out
        return out

    def steps(self):
        return [{SELECT: 1, RESOLVE: 2, DECOMPOSE: 3}[s] for s, _ in self.calls]


GOOD = dict(
    select={"keep": [1, 2]},
    resolve={"sentences": [{"n": 1, "text": "甲精华售价 299 元"}, {"n": 2, "text": "甲精华含 5% 烟酰胺"}]},
    decompose={"facts": [
        {"n": 1, "category": "价格区间", "claim": "甲精华售价 299 元", "span": "售价 299 元"},
        {"n": 2, "category": "成分", "claim": "甲精华含 5% 烟酰胺", "span": "含 5% 烟酰胺"}]})


def run(mode="steps", answer=ANSWER, **script):
    fake = Fake(**{**GOOD, **script})
    return extract_claims(answer, BRAND, PRODUCTS, mode=mode, llm=fake), fake


# ---------------------------------------------------------------- 规则筛句子
@pytest.mark.parametrize("answer,want", [
    (ANSWER, ["甲精华售价 299 元。", "它含 5% 烟酰胺。"]),
    ("甲不错。它很温和。这款也便宜。大家都喜欢。它很贵。", ["甲不错。", "它很温和。", "这款也便宜。"]),
    ("星云面霜很润。该产品不含酒精！", ["星云面霜很润。", "该产品不含酒精！"]),
    ("甲不错。其他品牌也可以。", ["甲不错。"]),
    ("甲不错。其中乙最贵。", ["甲不错。"]),
    ("甲不错。其含有烟酰胺。", ["甲不错。", "其含有烟酰胺。"]),
    ("### 1. **甲精华**\n- **价格**：299 元\n- 成分：烟酰胺\n\n### 2. 乙精华\n- 价格：500 元",
     ["### 1. **甲精华**", "- **价格**：299 元", "- 成分：烟酰胺"]),
    ("它很好。甲不错", ["甲不错"]),
    ("乙精华售价 500 元。它很贵。", []),
    ("", []),
])
def test_candidates(answer, want):
    from geo.scoring.extract_steps import sentences
    rows = sentences(answer)
    assert [rows[i] for i in candidates(rows, BRAND + PRODUCTS)] == want


def test_no_candidate_means_no_model_call():
    out, fake = run(answer="乙精华售价 500 元。它很贵。")
    assert out == [] and fake.calls == []


@pytest.mark.parametrize("mode", ["steps", "vote"])
def test_excluded_words_are_not_the_brand(mode):
    """品牌「檬栗」、剔除词「柠檬栗子」：说栗子的句子和跟着它的句子都不留，改写成栗子的也不要。"""
    def go(answer, text="檬栗精华售价 99 元"):
        fake = Fake(select={"keep": [1]}, resolve={"sentences": [{"n": 1, "text": text}]}, decompose={"facts": [
            {"n": 1, "category": "价格区间", "claim": text, "span": "99 元"}]})
        return extract_claims(answer, ["檬栗"], [], mode=mode, llm=fake, exclude=["柠檬栗子"]), fake
    out, fake = go("柠檬栗子 299 元。它很甜。")
    assert out == [] and fake.calls == []
    out, fake = go("柠檬栗子 299 元。檬栗精华 99 元。")
    assert len(out) == 1 and "不视为品牌：柠檬栗子" in fake.calls[0][1]
    assert "柠檬栗子 299 元" not in fake.calls[0][1].split("句子：")[1]
    assert go("檬栗精华 99 元。", text="柠檬栗子 99 元")[0] == []


# ---------------------------------------------------------------- 省钱版
def test_three_steps_one_call_each():
    out, fake = run()
    assert fake.steps() == [1, 2, 3]
    assert out == [{"category": "价格区间", "claim": "甲精华售价 299 元", "span": "售价 299 元"},
                   {"category": "成分", "claim": "甲精华含 5% 烟酰胺", "span": "含 5% 烟酰胺"}]


def test_stops_when_nothing_is_left():
    out, fake = run(select={"keep": []})
    assert out == [] and fake.steps() == [1]
    out, fake = run(resolve={"sentences": []})
    assert out == [] and fake.steps() == [1, 2]


def test_only_selected_and_resolved_sentences_go_on():
    _, fake = run(select={"keep": [2]}, resolve={"sentences": [{"n": 2, "text": "甲精华含 5% 烟酰胺"}, {"n": 1, "text": "甲精华售价 299 元"}]})
    assert "它含 5% 烟酰胺" in fake.calls[1][1].split("句子：")[1] and "299" not in fake.calls[1][1].split("句子：")[1]
    assert "299" not in fake.calls[2][1]  # 第一步没留下的，第二步编回来也不算


@pytest.mark.parametrize("text", [
    "它含 5% 烟酰胺", "这款精华含 5% 烟酰胺", "含 5% 烟酰胺", "甲精华含 10% 烟酰胺", "", None, 5])
def test_unresolved_or_changed_sentence_is_dropped(text):
    """没换成具体名称的、数字被改掉的，都不往下走。"""
    _, fake = run(select={"keep": [2]}, resolve={"sentences": [{"n": 2, "text": text}]})
    assert fake.steps() == [1, 2]


@pytest.mark.parametrize("fact", [
    {"n": 1, "category": "口碑", "claim": "甲精华口碑好", "span": "售价"},       # 类别不在八类里
    {"n": 9, "category": "成分", "claim": "甲精华含烟酰胺", "span": "烟酰胺"},   # 没有这一句
    {"n": 1, "category": "价格区间", "claim": "它售价 299 元", "span": "售价"},  # 还是说不清指谁
    {"n": 1, "category": "价格区间", "claim": "甲精华售价 199 元", "span": "售价 299 元"},  # 数字是编的
    {"n": 1, "category": "价格区间", "claim": "", "span": "售价 299 元"},
    {"category": "价格区间", "claim": "甲精华售价 299 元"}, "甲精华售价 299 元", None,
])
def test_bad_claims_are_dropped(fact):
    good = GOOD["decompose"]["facts"][1]
    assert run(decompose={"facts": [fact, good]})[0] == [{k: good[k] for k in ("category", "claim", "span")}]
    for mode in ("steps", "vote"):          # 给了说法、一条都用不了：是没有测到，不是「没有说法」
        with pytest.raises(LLMError):
            run(mode, decompose={"facts": [fact]})
    assert run(decompose={"facts": []})[0] == []


def test_span_is_always_original_text():
    out, _ = run(decompose={"facts": [{"n": 1, "category": "价格区间", "claim": "甲精华售价 299 元", "span": "价格为299元"}]})
    assert out[0]["span"] == "甲精华售价 299 元。" and out[0]["span"] in ANSWER


def test_same_claim_once_and_loose_numbering():
    fact = {"n": "[1]", "category": "价格区间", "claim": "甲精华售价 299 元", "span": "售价 299 元"}
    out, _ = run(select={"keep": ["1", "[2]", 2]}, decompose={"facts": [fact, dict(fact)]})
    assert len(out) == 1


@pytest.mark.parametrize("bad", [{}, {"keep": "1"}, {"keep": None}, LLMError("超时")])
def test_broken_reply_is_an_error_not_an_empty_list(bad):
    """模型坏了要让上层知道没测到，不能当成「没有事实」。"""
    with pytest.raises(LLMError):
        run(select=bad)


# ---------------------------------------------------------------- 投票版
YES, NO = {"keep": [1]}, {"keep": []}
ONE = "甲精华售价 299 元。"
SAID, UNSAID = {"sentences": [{"n": 1, "text": "甲精华售价 299 元"}]}, {"sentences": []}
FACT = {"facts": [{"n": 1, "category": "价格区间", "claim": "甲精华售价 299 元", "span": "售价 299 元"}]}


@pytest.mark.parametrize("select,resolve,steps,found", [
    ([YES], [SAID], [1, 1, 2, 2, 3], 1),                          # 前两次一致就不用问第三次
    ([YES, NO, YES], [SAID, UNSAID, SAID], [1, 1, 1, 2, 2, 2, 3], 1),  # 最多 7 次
    ([YES, NO, NO], [SAID], [1, 1, 1], 0),
    ([NO], [SAID], [1, 1], 0),
    ([YES], [UNSAID, SAID, UNSAID], [1, 1, 2, 2, 2], 0),
])
def test_vote_two_of_three(select, resolve, steps, found):
    out, fake = run("vote", ONE, select=select, resolve=resolve, decompose=FACT)
    assert fake.steps() == steps and len(out) == found


def test_vote_retries_twice():
    err = LLMError("超时")
    out, fake = run("vote", ONE, select=[err, err, YES], resolve=SAID, decompose=[err, {"facts": 1}, FACT])
    assert len(out) == 1 and fake.steps() == [1, 1, 1, 1, 2, 2, 3, 3, 3]
    with pytest.raises(LLMError):
        run("vote", ONE, select=YES, resolve=SAID, decompose=err)


def test_vote_undecided_is_an_error():
    """有一次一直失败，剩下两次又一正一反，定不下来就是没测到。"""
    err = LLMError("超时")
    with pytest.raises(LLMError):
        run("vote", ONE, select=[YES, NO, err], resolve=SAID, decompose=FACT)
    out, _ = run("vote", ONE, select=[YES, err, err, err, YES], resolve=SAID, decompose=FACT)
    assert len(out) == 1


def test_vote_context_window():
    before = "".join(f"前文第{i}句。" for i in range(6, 0, -1))
    after = "".join(f"后文第{i}句。" for i in range(1, 7))
    _, fake = run("vote", before + ONE + after, select=YES, resolve=SAID, decompose=FACT)
    first, second = fake.calls[0][1], fake.calls[2][1]
    assert "前文第5句" in first and "前文第6句" not in first and "后文第5句" in first and "后文第6句" not in first
    assert "前文第5句" in second and "前文第6句" not in second and "后文" not in second


@pytest.mark.parametrize("mode,want", [("steps", {SELECT: {0}, RESOLVE: {0}, DECOMPOSE: {0}}),
                                       ("vote", {SELECT: {0.2}, RESOLVE: {0.2}, DECOMPOSE: {0}})])
def test_temperature_sent_to_the_model(monkeypatch, mode, want):
    """看真正发出去的请求：只问一次的步骤用 0，问几次投票的用 0.2。"""
    fake, sent = Fake(**GOOD), {}

    def handler(request):
        body = json.loads(request.content)
        system, user = (m["content"] for m in body["messages"])
        sent.setdefault(system, set()).add(body["temperature"])
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(fake(system, user))}}]})
    monkeypatch.setattr(llm_client, "_client", lambda timeout: httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1/v1"))
    assert extract_claims(ANSWER, BRAND, PRODUCTS, mode=mode)
    assert sent == want


def test_unknown_mode():
    with pytest.raises(ValueError):
        extract_claims(ONE, BRAND, PRODUCTS, mode="single", llm=Fake())


# ---------------------------------------------------------------- 开关
@pytest.fixture()
def scored(monkeypatch):
    """打一次分。模型按提示词回话；broken 里的步骤会超时。"""
    monkeypatch.setattr("geo.scoring.r4.llm_conf", lambda: ("http://127.0.0.1/v1", "m", ""))

    def go(mode=None, broken=(), brand_match=None):
        if mode is None:
            monkeypatch.delenv("GEO_CLAIM_MODE", raising=False)
        else:
            monkeypatch.setenv("GEO_CLAIM_MODE", mode)
        fake, asked = Fake(**GOOD), []

        def reply(system, user, **kw):
            asked.append(system)
            if system in broken:
                raise LLMError("超时")
            if system == extract._SYSTEM:
                return {"brands": ["甲", "乙"], "facts": [{"category": "价格区间", "claim": "甲精华售价 299 元", "span": "售价 299 元"}]}
            return {"category": "neutral", "basis": "甲"} if system == r4._RUBRIC_SYSTEM else fake(system, user)

        monkeypatch.setattr("geo.llm.client.complete_json", reply)
        snap = {"_id": "s", "question_id": "q", "product_id": "p", "platform": "doubao", "collect_path": "c_web",
                "scoring_eligible": True, "model_or_product_version": "x", "raw_answer_full": ANSWER,
                "collect_method": "t", "collected_at": "2026-12-22T00:00:00Z", "cited_urls": []}
        facts = [{"fact_id": "f-1", "entity": "甲", "fact": "甲精华价格 299 元", "products": ["甲精华"]}]
        doc, _, _ = r4.score_snapshot(snap, "甲", fact_entries=facts, brand_match=brand_match)
        return doc, asked
    return go


@pytest.mark.parametrize("mode", [None, "", "single"])
def test_default_is_single(scored, mode):
    doc, asked = scored(mode)
    assert doc["claim_mode"] == "single" and len(doc["acc_items"]) == 1
    assert not {SELECT, RESOLVE, DECOMPOSE} & set(asked)


@pytest.mark.parametrize("mode", ["steps", "vote"])
def test_mode_switch(scored, mode):
    doc, asked = scored(mode)
    assert doc["claim_mode"] == mode and {SELECT, RESOLVE, DECOMPOSE} <= set(asked)
    assert doc["acc_status"] == doc["rank_status"] == "ok"
    assert doc["acc_items"][0]["verdict"] == "supported"
    json.dumps(doc["acc_items"], ensure_ascii=False)


@pytest.mark.parametrize("mode", ["steps", "vote"])
def test_scoring_passes_the_excluded_words(scored, mode):
    """品牌配置里的剔除词，打分时也要传给三步抽取。"""
    doc, asked = scored(mode, brand_match={"aliases": ["国货护肤品牌"], "exclude": ["甲精华"]})
    assert doc["dimensions"]["mention"]["score"] == 1.0
    assert doc["acc_status"] == "ok" and doc["acc_items"] == []


def test_steps_failure_only_affects_facts(scored):
    doc, _ = scored("steps", broken=(RESOLVE,))
    assert doc["acc_status"] == "unavailable" and doc["acc_items"] == [] and "acc" not in doc["dimensions"]
    assert doc["rank_status"] == "ok"
    doc, _ = scored("steps", broken=(extract._SYSTEM,))
    assert doc["acc_status"] == "ok" and doc["rank_status"] == "unavailable"


def test_wrong_mode_stops_the_run(scored, monkeypatch):
    """填错了要立刻报出来，不能悄悄按默认跑完，也不能被当成某条回答的问题。"""
    with pytest.raises(RuntimeError, match="GEO_CLAIM_MODE"):
        scored("step")
    monkeypatch.setenv("GEO_CLAIM_MODE", "step")
    with pytest.raises(RuntimeError) as e:
        claim_mode()
    assert not isinstance(e.value, (LLMError, ValueError))
