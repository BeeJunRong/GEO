"""AI 说错了什么：客户版只列人工确认过的；内部版按错误类型、平台列数量和例子。"""
from __future__ import annotations

import html
from collections import Counter
from typing import Any

from ..collector.platforms import platform_label
from ..scoring.quantities import normalize
from ..verify.queue import ERROR_NAMES, sentence

EXAMPLES = 3  # 每个平台每种错误最多举几个例子
_EN = {"factual": "Does not match the facts", "outdated": "Outdated", "confusion": "Mixed up with another product or brand",
       "overclaim": "Exaggerated effect", "bad_comparison": "Invalid comparison", "fabricated": "Made up"}
LABELS = {
    "zh": {"title": "说错的内容", "type": "错误类型", "round": "第 {n} 轮", "none": "没有判出说错的内容。", "missing": "没测到",
           "unreviewed": "其中还没有人工复核", "not_wrong": "人工判为没说错（不算在上面）", "fact_wrong": "是事实库该改（不算在上面）",
           "platform": "平台", "question": "问句", "quote": "回答原话", "fact": "资料里写的", "review": "复核", "said_wrong": "已确认", "to_review": "待复核",
           "none_rules": "规则能判的说法里没有判出说错的内容。",
           "unchecked": "{name}：文字类说法没有核对（{n} 条回答）。打分时没有交给模型对照品牌资料（GEO_CLAIM_LLM 是 off），只核对了规则能判的，例如价格和规格，可能还有没查出来的错误。",
           "waiting": "等重新打分（不算在上面）", "unmeasured": "{name}：{n} 条提到品牌的回答没测到说了什么，里面有没有说错不知道。",
           "note": "别的平台取各自最新的一轮，几个平台的数量不能相加。人工判为没说错或事实库该改的，准确率里已经去掉；综合分是打分时算好的，没有跟着变。",
           **ERROR_NAMES},
    "en": {"title": "Wrong Statements", "type": "Error type", "round": "round {n}", "none": "No wrong statements found.", "missing": "not measured",
           "unreviewed": "Of which not yet reviewed", "not_wrong": "Overruled by a reviewer (not counted above)",
           "fact_wrong": "Our facts need fixing (not counted above)",
           "platform": "Platform", "question": "Question", "quote": "Quote", "fact": "Brand facts", "review": "Review",
           "said_wrong": "confirmed", "to_review": "to review",
           "none_rules": "No wrong statements found among those the rules can check.",
           "unchecked": "{name}: wording was not checked in {n} answers. It was not sent to the model (GEO_CLAIM_LLM is off); only statements the rules can "
                        "check, such as prices and specs, were compared, so some mistakes may be missing here.",
           "waiting": "Waiting for rescoring (not counted above)", "unmeasured": "{name}: {n} answers that mention the brand were not checked.",
           "note": "Other platforms show their own latest round; do not add platforms up. Overruled statements are left out of the accuracy figure, "
                   "but the overall score was computed at scoring time and does not change.",
           **_EN},
}


def outcome(item: dict[str, Any]) -> str:
    """一条说法最后算什么：人工改判过的矛盾是 not_wrong 或 fact_wrong，不再算矛盾。

    waiting：打分之后事实改过，当时判的矛盾不能再用，和复核队列里的「等重新打分」是同一批。
    """
    if item.get("verdict") != "contradicted":
        return item.get("verdict") or "unverified"
    if item.get("status") == "waiting":
        return "waiting"
    result = (item.get("decision") or {}).get("result")
    return result if result in ("not_wrong", "fact_wrong") else "contradicted"


def _items(rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [(r, i) for r in rows if r["score"] for i in r["score"].get("acc_items") or []]


def _error(item: dict[str, Any]) -> str:
    return (item.get("decision") or {}).get("error_type") or item.get("error_type") or "factual"


def internal_html(platforms: list[tuple[str, int, list[dict[str, Any]]]], language: str) -> str:
    """platforms 是 [(平台, 第几轮, 那一轮的数据)]，一个平台一列，不相加。"""
    L, e = LABELS.get(language, LABELS["zh"]), html.escape
    columns, examples, notes, unchecked = [], [], [], []
    for platform, rnd, rows in platforms:
        n: Counter[str] = Counter()
        shown: Counter[str] = Counter()
        quoted: set[tuple] = set()
        for r, item in _items(rows):
            what = outcome(item)
            if what in ("not_wrong", "fact_wrong", "waiting"):
                n[what] += 1
            if what != "contradicted":
                continue
            kind, decided = _error(item), item.get("decision")
            n[kind] += 1
            n["unreviewed"] += not decided
            question = str((r["question"] or {}).get("text") or r["snapshot"].get("question_id") or "")
            if shown[kind] < EXAMPLES and (key := (question, normalize(item["span"]))) not in quoted:
                quoted.add(key)
                shown[kind] += 1
                examples.append((kind, platform_label(platform), question, sentence(r["snapshot"]["raw_answer_full"], item["span"], item["start"]),
                                 item.get("basis") or "", L["said_wrong"] if decided else L["to_review"]))
        # 只看提到品牌的回答：没提到的本来就没有说法可查，不能靠它们说「测过了」
        scores = [r["score"] for r in rows if r["score"]]
        ours = [s for s in scores if s["dimensions"]["mention"]["score"]]
        states = [s.get("acc_status", "ok") for s in ours]
        name, missed = f"{platform_label(platform)} {L['round'].format(n=rnd)}", states.count("unavailable")
        columns.append((name, n, bool(scores) and (not states or missed < len(states))))
        if missed:
            notes.append(L["unmeasured"].format(name=name, n=missed))
        unchecked.append(sum(s.get("claim_llm") == "off" and state == "ok" for s, state in zip(ours, states)))
        if unchecked[-1]:
            notes.append(L["unchecked"].format(name=name, n=unchecked[-1]))

    note = "".join(f"<p>{e(x)}</p>" for x in notes)
    kinds = [k for k in ERROR_NAMES if any(n[k] for _, n, _ in columns)]
    if not kinds and not any(n for _, n, _ in columns):
        nothing = L["missing"] if not columns[0][2] else L["none_rules"] if unchecked[0] else L["none"]
        return f"<h2>{e(L['title'])}</h2><p>{e(nothing)}</p>{note}"
    head = "".join(f"<th>{e(name)}</th>" for name, *_ in columns)
    body = "".join(
        f"<tr><td>{e(L[k])}</td>" + "".join(f"<td>{n[k] if ok else e(L['missing'])}</td>" for _, n, ok in columns) + "</tr>"
        for k in (*kinds, "unreviewed", "waiting", "not_wrong", "fact_wrong"))
    order = list(ERROR_NAMES)
    listed = "".join("<tr>" + "".join(f"<td>{e(x)}</td>" for x in (L[kind], *rest)) + "</tr>"
                     for kind, *rest in sorted(examples, key=lambda x: order.index(x[0])))
    names = "".join(f"<th>{e(L[k])}</th>" for k in ("type", "platform", "question", "quote", "fact", "review"))
    return (f"<h2>{e(L['title'])}</h2><table><tr><th>{e(L['type'])}</th>{head}</tr>{body}</table>{note}"
            + (f"<table><tr>{names}</tr>{listed}</table>" if listed else "") + f"<p class=\"meta\">{e(L['note'])}</p>")


def client_html(entries: list[dict[str, Any]], answered: bool) -> str:
    """只写人工确认过、现在还成立的。没有的时候话也一样，看不出有没有待复核的。"""
    if not answered:
        return ""
    e = html.escape
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for x in entries:
        if x["current"] and (x["decision"] or {}).get("result") == "said_wrong":
            groups.setdefault((x["question"], normalize(x["span"]), x["fact_id"], x["decision"]["error_type"]), []).append(x)
    shown: dict[tuple, set] = {}
    for (question, _, _, error), same in sorted(groups.items(), key=lambda g: g[0][0]):
        # 模型换过说法的，同一句话可能确认过两次：写出来一样的合成一行
        row = (question, sentence(same[0]["answer"], same[0]["span"], same[0]["start"]), same[0]["fact"], ERROR_NAMES[error])
        shown.setdefault(row, set()).update(x["snapshot_id"] for x in same)
    rows = "".join(
        f"<tr><td>{e(question)}</td><td>{e(quote)}" + (f"<div class='note'>{len(said)} 个回答这么说</div>" if len(said) > 1 else "")
        + f"</td><td>{e(fact)}</td><td>{e(error)}</td></tr>" for (question, quote, fact, error), said in shown.items())
    table = (f"<table><tr><th>问题</th><th>AI 的原话</th><th>正确说法</th><th>错在哪里</th></tr>{rows}</table>" if rows
             else "<p>这一轮没有人工确认说错的内容。</p>")
    return f"""<section>
<h2>AI 说错了什么</h2>
{table}
<p class="note">只列人工对照品牌资料核对过、确认说错的。没列出来的，不代表都说对了。</p>
</section>"""
