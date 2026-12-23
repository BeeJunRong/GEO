"""报表生成器（M1）。

- 先输出 HTML（可本地验证）；PDF 用 playwright page.pdf()，浏览器未装则跳过并标「未验证」。
- 一份报表只含一个平台（即一个通道），仅消费 scoring_eligible=true 的快照；默认排除示例数据（is_sample）。
- 一份报表只看一轮采集（缺省取最新一轮），不同轮次不混在一起算。
- 提及率同时给两个口径，都带 95% Wilson 区间：按回答数、按问句数（有提及的问句占比）。
- 主指标只算不含品牌名的问句；含品牌名的问句单列。空回答和已删除问句不进报表。
- 结论区 M1 用规则化摘要；LLM 结论撰写留接口（端点连通性未验证 R-05）。
"""
from __future__ import annotations

import html
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..collector.platforms import PLATFORMS, channel_of
from ..config import get_settings
from ..db import col
from ..questions.rules import LAYERS
from ..scoring.claims import to_day
from ..scoring.engine import RULE_VERSION
from ..scoring.layers import BUSINESS_WEIGHTS, LAYER_WEIGHTS, METRICS
from ..scoring.lexicon import RS_CATEGORY_SCORES, RS_NOT_MENTIONED
from ..scoring.persist import reviewed, score_pairs, unmeasured
from ..utils.product_match import product_name
from ..utils.snapshots import STRATEGIES, group_of, is_manual, latest_round, round_filter, valid_snapshots
from ..utils.soft_delete import live
from ..utils.stats import mean_score, ppi_helps, ppi_rate, tally, wilson
from ..verify import queue
from .mistakes import internal_html, outcome
from .sources import count_sites, has_source_info, resident_sites

# generator.py 位于 src/geo/report/，parents[3] 到项目根 GEO/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = PROJECT_ROOT / "artifacts" / "reports"
TOP_SITES = 15
RECOMMENDED = ("first", "recommend", "backup")  # 算「推荐」的档位，和评测集的口径一致
OVERRULED = {"not_wrong": "人工判为没说错", "fact_wrong": "是事实库该改", "waiting": "等重新打分"}  # 判过矛盾，现在不算的
MIN_LABELED = 20  # 抽检少于 20 条时，校正后的区间不可靠（按模拟数据定）

LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "title": "GEO 评测报表",
        "overview": "总览",
        "group": "问句分组",
        "natural": "不含品牌名（主指标）",
        "branded": "含品牌名（仅参考）",
        **{k: f"{v}（单列）" for k, v in STRATEGIES.items() if k != "natural"},
        "total_questions": "问句数",
        "answered": "有效回答",
        "group_note": "含品牌名的问句，回答几乎都会提到品牌，所以单独统计，不计入主指标。有效回答不含未采到的回答。",
        "no_data": "无数据",
        "reliability": "提及率与样本量",
        "mr_answers": "提及率：提及回答/有效回答（95% 区间）",
        "mr_questions": "有提及的问句占比：至少提及一次的问句/有回答的问句（95% 区间）",
        "repeats": "每题有效回答次数",
        "unstable": "多次回答不一致的问句",
        "reliability_note": "区间为 95% Wilson 区间。同一问句的多次回答彼此相关，按回答数算的区间会偏窄，对外引用时请同时看按问句数的一列。",
        "sites": "引用来源网站",
        "site": "网站",
        "sites_note": "数字为引用了该网站的回答数/有效回答数，同一回答引用同一网站多个页面只算一次。带引用链接的回答：{n}/{total}。",
        "sites_unknown": "另有 {n} 条没拿到来源数据，没有算进去，不等于没有引用。",
        "no_sites": "本轮没有抓到引用链接。",
        "resident": "常驻来源",
        "resident_note": "同一个问题多次问，至少八成回答都引用的网站（问 5 次时是 4 次）。问不到 3 次的问题不判。这里也包含带品牌名的问题，客户版只算没写品牌名的。",
        "resident_sites": "网站（出现次数/回答次数）",
        "no_source_data": "没有来源数据。",
        "no_resident": "没有反复出现的网站。",
        "not_measured": "没测到",
        "rec_check": "推荐率校正（不含品牌名的问句）",
        "rec_check_note": "模型判的推荐率会有偏差。这里用本品牌、本轮随机抽检的人工结果校正。抽检页会先显示机器结果，人工判断可能受影响，只作内部参考。",
        "round": "采集轮次",
        "collected": "采集日期",
        "repeat_no": "第几次",
        "avg_score": "GEO综合分",
        "mr": "提及率 MR",
        "pr": "位次分 PR",
        "rs": "推荐强度 RS",
        "acc": "准确率 ACC",
        "acc_note": "全部跳过",
        "formula": "GEO综合分按问题类型用不同的权重，依次是 MR/PR/RS/ACC（%，— 表示这一类不看这一项）：{weights}。没有分类的题用 35/25/25/15。哪一项没有可核对的内容或没测到，就跳过那一项，按剩下的权重重新算；这一类最看重的那一项缺了，就不出分。事实核验问的是常识，不算进综合分。汇总时，没提到品牌的回答算 0 分。",
        "unmeasured": "{n} 条回答有没测到的项，综合分的平均不用它们，按测到的回答估计。",
        "dimensions": f"维度汇总（{RULE_VERSION}）",
        "dimension": "维度",
        "score": "得分",
        "evidence": "口径与参与题数",
        "per_question": "问句级明细",
        "question": "问句",
        "mentioned": "MR 提及",
        "rank": "PR 位次(分)",
        "recommend": "RS 档位(分)",
        "acc_detail": "ACC 支持/反驳/未核实",
        "total": "总分",
        "traceability": "追溯链(snapshot_id)",
        "conclusion": "结论（规则化摘要）",
        "watermark_sample": "示例数据，非真实采集结果",
        "generated_at": "生成时间",
        "platform": "平台",
        "version": "问句集版本",
        "brand": "品牌",
        "llm_pending": "LLM 结论撰写待端点验证（R-05），当前为规则化摘要。",
    },
    "en": {
        "title": "GEO Evaluation Report",
        "overview": "Overview",
        "group": "Question group",
        "natural": "Without brand name (primary)",
        "branded": "With brand name (reference only)",
        "scenario": "Consumer scenario (separate)",
        "structured": "Structured prompt (separate)",
        "total_questions": "Questions",
        "answered": "Valid answers",
        "group_note": "Questions that already name the brand almost always get a mention, so they are reported separately and excluded from the primary metrics. Uncollected answers are not counted as valid.",
        "no_data": "no data",
        "reliability": "Mention Rate and Sample Size",
        "mr_answers": "Mention rate: mentioned / valid answers (95% CI)",
        "mr_questions": "Questions with a mention: at least one mention / answered questions (95% CI)",
        "repeats": "Valid answers per question",
        "unstable": "Questions with inconsistent answers",
        "reliability_note": "95% Wilson intervals. Repeated answers to one question are correlated, so the answer-level interval is too narrow; read it together with the question-level column.",
        "sites": "Cited Websites",
        "site": "Website",
        "sites_note": "Answers citing the site / valid answers; several pages of one site in one answer count once. Answers with citations: {n}/{total}.",
        "sites_unknown": "{n} more answers came without source data and are left out; that does not mean they cited nothing.",
        "no_sites": "No citation links captured in this round.",
        "resident": "Recurring Sources",
        "resident_note": "Sites cited in at least 80% of the repeated answers to one question (4 of 5). Questions asked fewer than 3 times are not judged. Includes questions with the brand name; the client report does not.",
        "resident_sites": "Sites (answers citing it / answers)",
        "no_source_data": "No source data.",
        "no_resident": "No recurring sites.",
        "not_measured": "not measured",
        "rec_check": "Recommendation Rate Correction (questions without brand name)",
        "rec_check_note": "Corrects model bias with this round's randomly sampled human checks. Reviewers see the machine result first, so treat it as internal reference only.",
        "round": "Round",
        "collected": "Collected",
        "repeat_no": "Repeat",
        "avg_score": "GEO Score",
        "mr": "MR Mention",
        "pr": "PR Rank",
        "rs": "RS Recommend",
        "acc": "ACC Accuracy",
        "acc_note": "all skipped",
        "formula": "The GEO score weighs MR/PR/RS/ACC by question type (%, — means not used): {weights}. Questions without a type use 35/25/25/15. A dimension that has nothing to check or was not measured is skipped and the remaining weights are renormalized; without the core dimension of its type an answer gets no score. General-knowledge questions (F) are left out. Answers that do not mention the brand score 0.",
        "unmeasured": "{n} answers have unmeasured dimensions; the average score is estimated from the measured ones.",
        "dimensions": f"Dimensions ({RULE_VERSION})",
        "dimension": "Dimension",
        "score": "Score",
        "evidence": "Definition & coverage",
        "per_question": "Per-question Detail",
        "question": "Question",
        "mentioned": "MR",
        "rank": "PR rank(score)",
        "recommend": "RS tier(score)",
        "acc_detail": "ACC sup/con/unverified",
        "total": "Total",
        "traceability": "Trace(snapshot_id)",
        "conclusion": "Conclusion (rule-based)",
        "watermark_sample": "SAMPLE DATA - not real collection",
        "generated_at": "Generated",
        "platform": "Platform",
        "version": "Question Set",
        "brand": "Brand",
        "llm_pending": "LLM conclusion pending endpoint verification (R-05); rule-based summary shown.",
    },
}


def collect_run_data(question_set_version: str, platform: str, include_sample: bool = False,
                     *, product_id: str,
                     collect_round: int | None = None) -> list[dict[str, Any]]:
    """联查一轮的 questions + eval_snapshots + scores。默认排除示例数据、空回答和已删除问句。"""
    collect_round = (collect_round
                     or latest_round(question_set_version, platform, product_id, include_sample) or 1)
    query: dict[str, Any] = {
        "question_set_version": question_set_version,
        "platform": platform,
        "collect_round": round_filter(collect_round),
        "collect_path": channel_of(platform),
        "scoring_eligible": True,
        "product_id": product_id,
    }
    if not include_sample:
        query["is_sample"] = {"$ne": True}
    scoll = col("scores")
    rows: list[dict[str, Any]] = []
    for s, q in valid_snapshots(query):
        sc = scoll.find_one({"snapshot_id": s.get("_id"), "rule_version": RULE_VERSION})
        rows.append({"question": q, "snapshot": s, "score": sc})
    claims = [i for r in rows if r["score"] for i in r["score"].get("acc_items") or [] if i.get("review_id")]
    found = {e["review_id"]: e for e in queue.entries({"_id": {"$in": [i["review_id"] for i in claims]}})}
    for i in claims:
        entry = found.get(i["review_id"]) or {}
        i["decision"], i["status"] = entry.get("decision"), entry.get("status")
    return rows


def _other_platforms(version: str, platform: str, product_id: str) -> list[tuple[str, int, list[dict[str, Any]]]]:
    """同一题集的其他平台，各取最新的一轮。"""
    rounds = [(p, latest_round(version, p, product_id)) for p in PLATFORMS if p != platform]
    return [(p, n, collect_run_data(version, p, product_id=product_id, collect_round=n)) for p, n in rounds if n]


APART = ("scenario", "structured")  # 单独出数、不进主指标的两种问法


def question_counts(question_set_version: str, product_id: str,
                    rows: list[dict[str, Any]]) -> dict[str, int]:
    """各组问句有多少题（含没采到回答的），用来看有效回答的覆盖情况。"""
    group = {q["question_id"]: group_of(q) for q in col("questions").find(
        live({"question_set_version": question_set_version, "frozen": True, "product_id": product_id}))}
    for r in rows:
        group.setdefault(r["snapshot"].get("question_id"), group_of(r["question"]))
    n = Counter(group.values())
    return {k: n[k] for k in ("natural", "branded", *APART)}


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """四维聚合：MR/PR/RS/ACC + GEO 综合分（与打分口径一致）。没有已打分的回答时各项为 None。"""
    scored = [r for r in rows if r["score"]]
    scores = [r["score"] for r in scored]
    mentioned = [bool(s["dimensions"]["mention"]["score"]) for s in scores]

    def dim_avg(key: str) -> float | None:
        # 缺这个维度表示没测到，不能当 0 分计入平均
        return mean_score([(m, (s["dimensions"].get(key) or {}).get("score")) for m, s in zip(mentioned, scores)])

    by_answer = [Counter(outcome(it) for it in s.get("acc_items") or []) for s in scores]
    claims = sum(by_answer, Counter())
    n_sup, n_con, n_unv = (claims[k] for k in ("supported", "contradicted", "unverified"))
    acc = round(n_sup / (n_sup + n_con), 4) if (n_sup + n_con) else None
    return {
        "scored": len(scored),
        "avg_score": mean_score(score_pairs(scores)),
        "mr": round(sum(mentioned) / len(scores), 4) if scores else None,
        "pr": dim_avg("rank_pr"), "rs": dim_avg("recommend"), "acc": acc,
        "pr_missing": sum("rank_pr" not in s["dimensions"] for s in scores),
        "rs_missing": sum("recommend" not in s["dimensions"] for s in scores),
        "acc_missing": sum(s.get("acc_status") == "unavailable" for s in scores),
        "avg_score_missing": sum(map(unmeasured, scores)),
        "acc_qs": sum(bool(c["supported"] + c["contradicted"]) for c in by_answer), "n_sup": n_sup, "n_con": n_con, "n_unv": n_unv,
    }


def _reliability(rows: list[dict[str, Any]]) -> dict[str, int]:
    """已打分回答的提及计数：按回答数、按问句数各一份。"""
    return tally((r["snapshot"].get("question_id"),
                  bool((r["score"].get("dimensions", {}).get("mention") or {}).get("score")))
                 for r in rows if r["score"])


def _row_layer(row: dict[str, Any]) -> str | None:
    return (row.get("question") or {}).get("intent_layer") or (row.get("score") or {}).get("intent_layer")


def _is_baseline_row(row: dict[str, Any]) -> bool:
    return (row.get("score") or {}).get("score_scope") == "common_sense_baseline"


def _mentions(row: dict[str, Any]) -> bool:
    return bool((row["score"]["dimensions"].get("mention") or {}).get("score"))


def layer_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """各类问题的层内分，和按 BUSINESS_WEIGHTS 合起来的品牌综合分。F 层是常识题，单独列。"""
    rows = [r for r in rows if group_of(r["question"]) not in APART]  # 另两种问法单独出数，不混进来
    brand_rows = [r for r in rows if not _is_baseline_row(r)]
    layers: dict[str, Any] = {}
    for layer in sorted(BUSINESS_WEIGHTS):
        group_rows = [r for r in brand_rows if _row_layer(r) == layer]
        scored = [r for r in group_rows if r.get("score")]
        valid = [r for r in scored if r["score"].get("score_status") == "ok"
                 and r["score"].get("layer_score") is not None]
        ok = {id(r) for r in valid}
        score = mean_score([(_mentions(r), r["score"]["layer_score"] if id(r) in ok else None) for r in scored])
        layers[layer] = {
            "n": len(group_rows),
            "valid_n": len(valid),
            "score": score,
            "coverage": round(sum(r["score"].get("coverage") or 0 for r in valid) / len(valid), 4) if valid else 0.0,
            "status": "ok" if score is not None else ("insufficient_data" if group_rows else "no_data"),
            "core_missing": sorted({m for r in scored for m in r["score"].get("core_missing", [])}),
        }

    present = [layer for layer in BUSINESS_WEIGHTS if layers[layer]["n"]]
    missing = [layer for layer in present if layers[layer]["score"] is None]
    composite = None
    if present and not missing:
        composite = round(sum(BUSINESS_WEIGHTS[x] * layers[x]["score"] for x in present) / sum(BUSINESS_WEIGHTS[x] for x in present), 4)

    baseline_rows = [r for r in rows if _is_baseline_row(r)]
    return {
        "layers": layers, "composite": composite,
        "composite_status": "insufficient_data" if missing else "ok" if present else "no_data", "composite_missing": missing,
        "common_sense_baseline": {"n": len(baseline_rows), "score": mean_score([(_mentions(r), None if unmeasured(r["score"]) else r["score"]["total_score"]) for r in baseline_rows])},
    }


def build_report_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """内部报表的概览汇总：顶层 k/n 是主指标，只算不含品牌名的自然原题；另有分层分和综合分。"""
    def group(group_rows: list[dict[str, Any]]) -> dict[str, int]:
        rel = _reliability(group_rows)
        return {"k": rel["k"], "n": rel["n"], "k_q": rel["k_q"], "n_q": rel["n_q"]}

    each = {k: group([r for r in rows if group_of(r["question"]) == k]) for k in ("natural", "branded", *APART)}
    return {**each["natural"], **each, **layer_summary(rows)}


def _human_category(score: dict[str, Any]) -> str | None:
    """人工抽检认定的推荐档位；标了不一致但没写正确档位时返回 None。"""
    review = score["manual_review"]
    if review.get("agree"):
        return score["dimensions"]["recommend"].get("category")
    category = review.get("category")
    return category if category in RS_CATEGORY_SCORES or category == RS_NOT_MENTIONED else None


def _recommend_check(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """推荐率：模型判的比例，和用人工抽检校正后的比例。不满足校正前提时 corrected 为 None，reason 写原因。

    抽检样本按快照编号的哈希抽取，和回答内容无关，等于随机抽；只有全部看完才算数，
    挑着看的几条不是随机样本。rows 来自同一品牌同一轮，所以不会混进别处的标注。
    """
    scores = [r["score"] for r in rows if r["score"] and "recommend" in r["score"].get("dimensions", {})]
    model = [s["dimensions"]["recommend"].get("category") in RECOMMENDED for s in scores]
    out = {**ppi_rate(model, [], []), "reason": None}
    if not scores:
        return {**out, "reason": "没有数据"}

    sampled = [(s, m) for s, m in zip(scores, model) if s.get("sample_flag")]
    done = [(s, m) for s, m in sampled if reviewed(s)]
    known = [(cat in RECOMMENDED, m) for s, m in done if (cat := _human_category(s))]
    out["n_labeled"] = len(known)
    if len(done) < len(sampled):
        return {**out, "reason": f"抽检还没做完（{len(done)}/{len(sampled)}），做完才能校正"}
    if len(known) < len(done):
        return {**out, "reason": f"有 {len(done) - len(known)} 条标了不一致，但没有写明正确的推荐档位"}
    if len(known) < MIN_LABELED:
        return {**out, "reason": f"抽检只有 {len(known)} 条，至少要 {MIN_LABELED} 条"}
    human, judged = [h for h, _ in known], [m for _, m in known]
    if not ppi_helps(judged, human):
        k, n = sum(human), len(human)
        lo, hi = wilson(k, n)
        return {**out, "reason": f"模型和人工差得太多，校正帮不上忙，请只看人工结果：{k}/{n}（{lo:.1%}–{hi:.1%}）"}
    return {**ppi_rate(model, judged, human), "reason": None}


def manual_note(rows: list[dict[str, Any]]) -> str:
    """这一轮是人工录入的：谁导的、哪天导的。自动采集的返回空。"""
    snaps = [r["snapshot"] for r in rows if is_manual(r["snapshot"])]
    if not snaps:
        return ""
    who = "、".join(sorted({s.get("imported_by") or "未知" for s in snaps}))
    days = "、".join(sorted({str(d) for s in snaps if (d := to_day(s.get("imported_at")))}))
    return (f"人工录入：由人在网页上提问，再把回答录进系统。{who} 在 {days} 导入，{len(snaps)} 条回答。"
            "和自动采集的轮次对比时，差别可能来自提问方式。")


def render_html(rows: list[dict[str, Any]], language: str, brand_name: str, include_sample: bool,
                counts: dict[str, int], collect_round: int | None = None,
                others: list[tuple[str, int, list[dict[str, Any]]]] | None = None) -> str:
    L = LABELS.get(language, LABELS["zh"])
    natural, branded = ([r for r in rows if group_of(r["question"]) == k] for k in ("natural", "branded"))
    apart = {k: g for k in APART if (g := [r for r in rows if group_of(r["question"]) == k])}  # 问过才列
    st, bst = _stats(natural), _stats(branded)
    ast = {k: _stats(g) for k, g in apart.items()}
    e = html.escape
    now = datetime.now(timezone.utc).isoformat()

    def show(s: dict[str, Any], key: str) -> str:
        if s[key] is not None:
            return str(s[key])
        if s.get(f"{key}_missing"):
            return L["not_measured"]
        return L["acc_note"] if key == "acc" and s["scored"] else L["no_data"]

    overview_rows = "".join(
        f"<tr><td>{e(L[key])}</td><td>{counts.get(key, 0)}</td><td>{s['scored']}</td>"
        + "".join(f"<td>{e(show(s, k))}</td>" for k in ("avg_score", "mr", "pr", "rs", "acc")) + "</tr>"
        for key, s in (("natural", st), ("branded", bst), *ast.items())
    )

    def rate(k: int, n: int) -> str:
        ci = wilson(k, n)
        return f"{k}/{n} = {k / n:.1%}（{ci[0]:.1%}–{ci[1]:.1%}）" if ci else L["no_data"]

    rel, brel = _reliability(natural), _reliability(branded)
    rel_rows = "".join(
        f"<tr><td>{e(L[key])}</td><td>{e(rate(x['k'], x['n']))}</td><td>{e(rate(x['k_q'], x['n_q']))}</td>"
        f"<td>{x['min_rep'] if x['min_rep'] == x['max_rep'] else str(x['min_rep']) + '–' + str(x['max_rep'])}</td>"
        f"<td>{x['unstable']}</td></tr>"
        for key, x in (("natural", rel), ("branded", brel), *((k, _reliability(g)) for k, g in apart.items()))
    )

    known_n, known_b = ([r for r in g if has_source_info(r)] for g in (natural, branded))
    (site_n, cite_n), (site_b, cite_b) = count_sites(known_n), count_sites(known_b)
    known, shown = len(known_n) + len(known_b), len(natural) + len(branded)
    top = sorted(set(site_n) | set(site_b), key=lambda h: (-site_n[h], -site_b[h], h))[:TOP_SITES]
    if top:
        site_rows = "".join(f"<tr><td>{e(h)}</td><td>{site_n[h]}/{len(known_n)}</td>"
                            f"<td>{site_b[h]}/{len(known_b)}</td></tr>" for h in top)
        sites_html = (f"<table><tr><th>{e(L['site'])}</th><th>{e(L['natural'])}</th><th>{e(L['branded'])}</th></tr>"
                      f"{site_rows}</table>"
                      f"<p class=\"meta\">{e(L['sites_note'].format(n=cite_n + cite_b, total=known))}</p>")
    else:
        sites_html = f"<p class=\"meta\">{e(L['no_sites'] if known else L['no_source_data'])}</p>"
    if known and known < shown:
        sites_html += f"<p class=\"meta\">{e(L['sites_unknown'].format(n=shown - known))}</p>"

    resident = [(q["question"], "、".join(f"{h}（{n}/{q['asked']}）" for h, n in q["sites"]))
                for q in resident_sites(natural + branded) if q["sites"]]
    if resident:
        resident_html = (f"<table><tr><th>{e(L['question'])}</th><th>{e(L['resident_sites'])}</th></tr>"
                         + "".join(f"<tr><td>{e(q)}</td><td>{e(hosts)}</td></tr>" for q, hosts in resident)
                         + "</table>")
    else:
        resident_html = f"<p>{e(L['no_resident'] if top else L['no_source_data'])}</p>"

    rec = _recommend_check(natural)
    raw = f"模型判的推荐率 {rec['raw']:.1%}" if rec["raw"] is not None else "推荐率"
    if rec["corrected"] is None:
        rec_text = f"{raw}，暂不校正：{rec['reason']}。"
    else:
        rec_text = (f"{raw}；随机抽检 {rec['n_labeled']} 条，校正后 {rec['corrected']:.1%}"
                    f"（95% 区间 {rec['ci'][0]:.1%}–{rec['ci'][1]:.1%}）。")

    days = sorted({str(day) for r in rows if (day := to_day(r["snapshot"].get("collected_at")))})
    period = (days[0] if days[0] == days[-1] else f"{days[0]} – {days[-1]}") if days else "-"

    def acc_ev(s: dict[str, Any]) -> str:
        missed = f"，{s['acc_missing']} 条没测到" if s["acc_missing"] else ""
        return f"支持{s['n_sup']}/反驳{s['n_con']}/未核实{s['n_unv']}（{s['acc_qs']} 条回答{missed}）"

    def missing(key: str, what: str) -> str:
        n = st[key] + bst[key]
        return f"；{n} 条没测到{what}，不计入平均" if n else ""

    dim_defs = [
        ("MR 提及率", "mr", "提及品牌的回答数/有效回答数"),
        ("PR 位次分", "pr", "PR=1/log2(rank+1)，未提及=0" + missing("pr_missing", "位次")),
        ("RS 推荐强度", "rs", "rubric rs2：首选1/一般推荐0.7/备选0.4/中性0.2/负面0；未提及=0"
         + missing("rs_missing", "推荐态度")),
        ("ACC 准确率", "acc", f"不含品牌名：{acc_ev(st)}；含品牌名：{acc_ev(bst)}"),
    ]
    dim_rows = "".join(
        f"<tr><td>{e(name)}</td><td>{e(show(st, key))}</td><td>{e(show(bst, key))}</td><td>{e(ev)}</td></tr>"
        for name, key, ev in dim_defs
    )
    # 五类题的权重各不相同，写一个数会误导，放到说明里一类一类写
    weights_text = "；".join(f"{LAYERS[x][0]}：" + "/".join(f"{w[m] * 100:.0f}" if m in w else "—" for m in METRICS)
                            for x, w in LAYER_WEIGHTS.items())

    q_rows = ""
    def order(r: dict[str, Any]) -> tuple:
        return str(r["snapshot"].get("question_id")), r["snapshot"].get("repeat_idx") or 1

    for r in [r for g in (natural, branded, *apart.values()) for r in sorted(g, key=order)]:
        q = r["question"] or {}
        s = r["snapshot"]
        sc = r["score"] or {}
        dims = sc.get("dimensions", {}) if sc else {}
        mr_d = dims.get("mention", {})
        pr_d = dims.get("rank_pr", {})
        rs_d = dims.get("recommend", {})
        claims = Counter(outcome(it) for it in sc.get("acc_items") or [])
        sup, con, unv = (claims[k] for k in ("supported", "contradicted", "unverified"))
        if pr_d:
            rank_txt = f"{pr_d.get('rank', '-') if mr_d.get('score') else '-'}（{pr_d.get('score', 0)}）"
        else:
            rank_txt = L["not_measured"] if sc else "-"
        partial = bool(sc) and unmeasured(sc)
        why = [L["not_measured"]] if sc.get("acc_status") == "unavailable" else [
            f"{claims[k]} 条{text}" for k, text in OVERRULED.items() if claims[k]] or ([] if "acc" in dims else ["跳过"])
        rec_txt = f"{rs_d['category']}（{rs_d['score']}）" if rs_d else L["not_measured"] if sc else "-"
        q_rows += (
            f"<tr><td>{e(str(q.get('text') or s.get('question_id') or ''))}</td>"
            f"<td>{e(L[group_of(q)])}</td>"
            f"<td>{s.get('repeat_idx') or 1}</td>"
            f"<td>{'✓' if mr_d.get('score') else '✗'}</td>"
            f"<td>{e(rank_txt)}</td>"
            f"<td>{e(rec_txt)}</td>"
            f"<td>{sup}/{con}/{unv}{e('（' + '，'.join(why) + '）') if why else ''}</td>"
            f"<td>{e(L['not_measured']) if partial else sc.get('total_score', '')}</td><td>{e(str(s.get('_id','')))}</td></tr>"
        )

    by_hand = f"<div class='wm'>{e(note)}</div>" if (note := manual_note(rows)) else ""
    platform = str(rows[0]["snapshot"].get("platform", "")) if rows else ""
    partial_n = st["avg_score_missing"] + bst["avg_score_missing"]
    watermark = (
        f"<div class='wm'>{e(L['watermark_sample'])}</div>" if include_sample else ""
    )

    return f"""<!DOCTYPE html><html lang="{language}"><head><meta charset="utf-8">
<title>{e(L['title'])}</title><style>
body{{font-family:'Microsoft YaHei',Arial,sans-serif;margin:32px;color:#222}}
h1{{border-bottom:2px solid #c00;padding-bottom:8px}}
table{{border-collapse:collapse;width:100%;margin:12px 0}}
th,td{{border:1px solid #ccc;padding:6px 8px;font-size:13px;text-align:left}}
th{{background:#f5f5f5}}
.meta{{color:#666;font-size:13px}}
.wm{{background:#fff3cd;border:1px solid #ffc107;padding:8px;margin:12px 0;font-weight:bold}}
</style></head><body>
{watermark}
<h1>{e(L['title'])} · {e(brand_name)}</h1>
<div class="meta">{e(L['platform'])}: {e(platform)} |
{e(L['version'])}: {e(str(rows[0]['snapshot'].get('question_set_version','') if rows else ''))} |
{e(L['round'])}: {collect_round or '-'} |
{e(L['collected'])}: {e(period)} |
{e(L['generated_at'])}: {now}</div>
{by_hand}
<h2>{e(L['overview'])}</h2>
<table><tr><th>{e(L['group'])}</th><th>{e(L['total_questions'])}</th><th>{e(L['answered'])}</th><th>{e(L['avg_score'])}</th><th>{e(L['mr'])}</th>
<th>{e(L['pr'])}</th><th>{e(L['rs'])}</th><th>{e(L['acc'])}</th></tr>
{overview_rows}</table>
<p class="meta">{e(L['group_note'])}</p>
<p class="meta">{e(L['formula'].format(weights=weights_text))}{e(L['unmeasured'].format(n=partial_n)) if partial_n else ''}</p>
<h2>{e(L['reliability'])}</h2>
<table><tr><th>{e(L['group'])}</th><th>{e(L['mr_answers'])}</th><th>{e(L['mr_questions'])}</th><th>{e(L['repeats'])}</th><th>{e(L['unstable'])}</th></tr>
{rel_rows}</table>
<p class="meta">{e(L['reliability_note'])}</p>
<h2>{e(L['sites'])}</h2>
{sites_html}
<h2>{e(L['resident'])}</h2>
{resident_html}
<p class="meta">{e(L['resident_note'])}</p>
<h2>{e(L['dimensions'])}</h2>
<table><tr><th>{e(L['dimension'])}</th><th>{e(L['score'])} · {e(L['natural'])}</th><th>{e(L['score'])} · {e(L['branded'])}</th><th>{e(L['evidence'])}</th></tr>
{dim_rows}</table>
<h2>{e(L['rec_check'])}</h2>
<p>{e(rec_text)}</p>
<p class="meta">{e(L['rec_check_note'])}</p>
{internal_html([(platform, collect_round or 1, rows), *(others or [])], language)}
<h2>{e(L['per_question'])}</h2>
<table><tr><th>{e(L['question'])}</th><th>{e(L['group'])}</th><th>{e(L['repeat_no'])}</th><th>{e(L['mentioned'])}</th><th>{e(L['rank'])}</th>
<th>{e(L['recommend'])}</th><th>{e(L['acc_detail'])}</th><th>{e(L['total'])}</th><th>{e(L['traceability'])}</th></tr>
{q_rows}</table>
<h2>{e(L['conclusion'])}</h2>
<p>{e(L['llm_pending'])}</p>
<p>规则摘要：不含品牌名的问句 {counts['natural']} 条，有效回答 {st['scored']} 条，GEO综合分 {show(st, 'avg_score')}（MR={show(st, 'mr')}、PR={show(st, 'pr')}、RS={show(st, 'rs')}、ACC={show(st, 'acc')}）。含品牌名的问句 {counts['branded']} 条，有效回答 {bst['scored']} 条，单列参考。</p>
</body></html>"""


def html_to_pdf(html_path: Path, pdf_path: Path) -> tuple[Path | None, str]:
    """playwright page.pdf()。浏览器未装/失败则返回 (None, 原因)，标「未验证」。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, "playwright 未安装，PDF 跳过（未验证）"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(html_path.resolve().as_uri())
            page.pdf(path=str(pdf_path), format="A4")
            browser.close()
        return pdf_path, "ok"
    except Exception as exc:  # noqa: BLE001
        return None, f"PDF 转换失败（未验证）: {exc}"


def new_run_id(prefix: str) -> str:
    """报表编号，也是文件名。带随机后缀：两个品牌同一秒出报表时不能互相覆盖。"""
    return f"{prefix}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


def generate_report(
    question_set_version: str,
    platform: str,
    language: str | None = None,
    brand_name: str | None = None,
    include_sample: bool = False,
    make_pdf: bool = False,
    *,
    product_id: str,
    collect_round: int | None = None,
) -> dict[str, Any]:
    """生成一轮采集的报表：HTML 必出；PDF 可选（未验证则标注）。写 report_runs。"""
    brand_name = brand_name or product_name(product_id)
    lang = language or get_settings().report_language
    collect_round = (collect_round
                     or latest_round(question_set_version, platform, product_id, include_sample) or 1)
    rows = collect_run_data(question_set_version, platform, include_sample=include_sample,
                            product_id=product_id, collect_round=collect_round)
    summary = build_report_summary(rows)
    html_str = render_html(rows, lang, brand_name, include_sample,
                           question_counts(question_set_version, product_id, rows), collect_round,
                           _other_platforms(question_set_version, platform, product_id))

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = new_run_id(f"run-{question_set_version}-{platform}")
    html_path = REPORT_DIR / f"{run_id}.html"
    html_path.write_text(html_str, encoding="utf-8")

    pdf_path: Path | None = None
    pdf_note = "未生成"
    if make_pdf:
        pdf_path, pdf_note = html_to_pdf(html_path, REPORT_DIR / f"{run_id}.pdf")

    col("report_runs").insert_one({
        "run_id": run_id,
        "audience": "internal",
        "review": {"status": "draft", "by": None, "at": None, "note": ""},
        "question_set_version": question_set_version,
        "platform": platform,
        "language": lang,
        "brand": brand_name,
        "include_sample": include_sample,
        "html_path": str(html_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_note": pdf_note,
        "row_count": len(rows),
        "summary": summary,
        "collect_round": collect_round,
        "manual": any(is_manual(r["snapshot"]) for r in rows),
        "product_id": product_id,
        "created_at": datetime.now(timezone.utc),
    })
    return {
        "run_id": run_id,
        "html_path": str(html_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_note": pdf_note,
        "row_count": len(rows),
        "summary": summary,
        "language": lang,
    }
