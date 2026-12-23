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

_SENTENCE = re.compile(r"[^。！？!?；;\n]+")


def check(product_id: str, title: str, text: str) -> dict[str, Any]:
    """{wrong: [{said, fact}] 和资料对不上的, problems: [别的毛病], mentions: 提到品牌几次, facts: 核对用了几条事实}"""
    facts = usable_facts(product_id)
    words, exclude = brand_config(product_id)
    by_id = {f["fact_id"]: f["fact"] for f in facts}
    wrong = []
    for s in (m[0].strip() for m in _SENTENCE.finditer(f"{title}\n{text}")):
        if s and (v := judge_claim(s, "", facts, words)).verdict == CONTRADICTED:
            wrong.append({"said": s, "fact": by_id.get(v.fact_id, "")})
    _, problems = verify_draft({"title": title, "body_paragraphs": [text], "used_fact_ids": list(by_id), "entity": product_name(product_id)},
                               facts, rivals=rivals(product_id), avoid=voice_of(product_id)["avoid"])
    return {"wrong": wrong, "problems": problems, "mentions": len(find_mentions(f"{title}\n{text}", words, exclude)), "facts": len(facts)}
