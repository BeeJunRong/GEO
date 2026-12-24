"""检查别人写的稿：写手、媒体、达人交来的文章，发之前过一遍。只用程序规则，不用模型，不存。docs/31 §3.6。"""
from __future__ import annotations

import re
from typing import Any

from ..facts.store import usable_facts
from ..scoring.claims import CONTRADICTED, judge_claim
from ..utils.product_match import brand_config, find_mentions, product_name
from .generator import rivals
from .verifier import verify_draft
from .voice import voice_of

_SENTENCE = re.compile(r"[^。！？!?；;\n]{1,300}")  # 太长的切开：核对一句的时间随长度翻倍地涨


def wrong_claims(product_id: str, texts: list[tuple[str, str]], limit: int | None = None) -> tuple[list[dict[str, str]], int, int]:
    """[(出处, 文字)] 里和资料对不上的话。返回 (对不上的, 看了几句, 用了几条事实)。同样的话只算一次。"""
    facts = usable_facts(product_id)
    words, _ = brand_config(product_id)
    by_id = {f["fact_id"]: f["fact"] for f in facts}
    said: dict[str, str] = {}
    for where, text in texts if facts else []:
        for m in _SENTENCE.finditer(text):
            if m[0].strip():
                said.setdefault(m[0].strip(), where)
    rows = list(said.items())[:limit]
    wrong = [{"said": s, "fact": by_id.get(v.fact_id, ""), "where": where} for s, where in rows
             if (v := judge_claim(s, "", facts, words)).verdict == CONTRADICTED]
    return wrong, len(rows), len(facts)


def check(product_id: str, title: str, text: str) -> dict[str, Any]:
    """{wrong: [{said, fact}] 和资料对不上的, problems: [别的毛病], mentions: 提到品牌几次, facts: 核对用了几条事实}"""
    facts = usable_facts(product_id)
    words, exclude = brand_config(product_id)
    wrong = [{k: w[k] for k in ("said", "fact")} for w in wrong_claims(product_id, [("", f"{title}\n{text}")])[0]]
    _, problems = verify_draft({"title": title, "body_paragraphs": [text], "used_fact_ids": [f["fact_id"] for f in facts], "entity": product_name(product_id)},
                               facts, rivals=rivals(product_id), avoid=voice_of(product_id)["avoid"])
    return {"wrong": wrong, "problems": problems, "mentions": len(find_mentions(f"{title}\n{text}", words, exclude)), "facts": len(facts)}
