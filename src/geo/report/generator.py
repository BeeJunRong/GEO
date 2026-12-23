"""报表生成器（M1）。

- 先输出 HTML（可本地验证）；PDF 用 playwright page.pdf()，浏览器未装则跳过并标「未验证」。
- 仅消费 collect_path=c_web 且 scoring_eligible=true 的快照；默认排除示例数据（is_sample）。
- 一份报表只看一轮采集（缺省取最新一轮），不同轮次不混在一起算。
- 提及率同时给两个口径，都带 95% Wilson 区间：按回答数、按问句数（有提及的问句占比）。
- 主指标只算不含品牌名的问句；含品牌名的问句单列。空回答和已删除问句不进报表。
- 结论区 M1 用规则化摘要；LLM 结论撰写留接口（端点连通性未验证 R-05）。
"""
from __future__ import annotations

import html
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config import get_settings
from ..db import col
from ..scoring.engine import RULE_VERSION
from ..stats import wilson
from ..utils.product_match import product_name
from ..utils.snapshots import is_brand_question, latest_round, round_filter, valid_snapshots
from ..utils.soft_delete import live

# generator.py 位于 src/geo/report/，parents[3] 到项目根 GEO/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = PROJECT_ROOT / "artifacts" / "reports"
TOP_SITES = 15
PLATFORM_HOSTS = ("doubao.com",)  # 平台自己的页面链接，不算引用来源

LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "title": "GEO 评测报表",
        "overview": "总览",
        "group": "问句分组",
        "natural": "不含品牌名（主指标）",
        "branded": "含品牌名（仅参考）",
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
        "no_sites": "本轮没有抓到引用链接。",
        "round": "采集轮次",
        "collected": "采集日期",
        "repeat_no": "第几次",
        "avg_score": "GEO诊断指数（非主指标）",
        "mr": "提及率 MR",
        "pr": "位次分 PR",
        "rs": "推荐强度 RS",
        "acc": "准确率 ACC",
        "acc_note": "全部跳过",
        "formula": "GEO诊断指数 = 0.35·MR + 0.25·PR + 0.25·RS + 0.15·ACC；仅内部诊断，不作对外主指标；单题缺 ACC 事实点时该维度跳过、按参与权重归一化（/0.85）。",
        "dimensions": f"维度汇总（{RULE_VERSION}）",
        "dimension": "维度",
        "score": "得分",
        "weight": "权重",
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
        "channel": "采集通道",
        "stability": "平均稳定性（按问句）",
        "intent": "意图层",
        "intent_breakdown": "意图层分层明细",
        "intent_note": "同层分别按回答数和问句数给 k/n 与 Wilson 区间；不同通道/引擎不得合并为主率。",
        "version": "问句集版本",
        "brand": "品牌",
        "llm_pending": "当前为规则化摘要。总分仅作诊断指数；PR/RS 含模型辅助，人工一致率未达标前不得对外承诺；ACC 请同时查看支持/反驳/未核实覆盖。",
    },
    "en": {
        "title": "GEO Evaluation Report",
        "overview": "Overview",
        "group": "Question group",
        "natural": "Without brand name (primary)",
        "branded": "With brand name (reference only)",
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
        "no_sites": "No citation links captured in this round.",
        "round": "Round",
        "collected": "Collected",
        "repeat_no": "Repeat",
        "avg_score": "GEO diagnostic index (not primary)",
        "mr": "MR Mention",
        "pr": "PR Rank",
        "rs": "RS Recommend",
        "acc": "ACC Accuracy",
        "acc_note": "all skipped",
        "formula": "GEO diagnostic index = 0.35·MR + 0.25·PR + 0.25·RS + 0.15·ACC; diagnostic only, not a primary external metric; per-question ACC skipped when no facts (normalized by participating weights, /0.85).",
        "dimensions": f"Dimensions ({RULE_VERSION})",
        "dimension": "Dimension",
        "score": "Score",
        "weight": "Weight",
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
        "channel": "Collection channel",
        "stability": "Mean stability (by question)",
        "intent": "Intent layer",
        "intent_breakdown": "Intent-layer breakdown",
        "intent_note": "Each layer reports k/n and Wilson intervals by answer and by question; never merge channels/engines into a primary rate.",
        "version": "Question Set",
        "brand": "Brand",
        "llm_pending": "Rule-based summary. Total score is diagnostic only; PR/RS use model assistance and must not be externally promised before review agreement; show ACC supported/contradicted/unverified coverage.",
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
        "collect_path": "c_web",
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
    return rows


def question_counts(question_set_version: str, product_id: str,
                    rows: list[dict[str, Any]]) -> dict[str, int]:
    """两组问句各有多少题（含没采到回答的），用来看有效回答的覆盖情况。"""
    group = {q["question_id"]: is_brand_question(q) for q in col("questions").find(
        live({"question_set_version": question_set_version, "frozen": True, "product_id": product_id}))}
    for r in rows:
        group.setdefault(r["snapshot"].get("question_id"), is_brand_question(r["question"]))
    branded = sum(group.values())
    return {"natural": len(group) - branded, "branded": branded}


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """四维聚合：MR/PR/RS/ACC + GEO 综合分（与打分口径一致）。没有已打分的回答时各项为 None。"""
    scored = [r for r in rows if r["score"]]
    totals = [r["score"]["total_score"] for r in scored]

    def dim_avg(key: str) -> float | None:
        vals = [(r["score"].get("dimensions", {}).get(key) or {}).get("score", 0.0) for r in scored]
        return round(sum(vals) / len(vals), 4) if vals else None

    mr = dim_avg("mention")
    pr = dim_avg("rank_pr")
    rs = dim_avg("recommend")
    n_sup = n_con = n_unv = acc_qs = 0
    for r in scored:
        if "acc" in r["score"].get("dimensions", {}):
            acc_qs += 1
        for it in r["score"].get("acc_items", []) or []:
            v = it.get("verdict")
            if v == "supported":
                n_sup += 1
            elif v == "contradicted":
                n_con += 1
            else:
                n_unv += 1
    acc = round(n_sup / (n_sup + n_con), 4) if (n_sup + n_con) else None
    return {
        "scored": len(scored),
        "avg_score": round(sum(totals) / len(totals), 4) if totals else None,
        "mr": mr, "pr": pr, "rs": rs, "acc": acc,
        "acc_qs": acc_qs, "n_sup": n_sup, "n_con": n_con, "n_unv": n_unv,
    }


def _reliability(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """提及率的样本量：按回答数和按问句数各算一次，另给重复次数和不一致的问句数。"""
    by_q: dict[Any, list[bool]] = {}
    for r in rows:
        if r["score"]:
            hit = bool((r["score"].get("dimensions", {}).get("mention") or {}).get("score"))
            by_q.setdefault(r["snapshot"].get("question_id"), []).append(hit)
    times = [len(v) for v in by_q.values()]
    stability = (round(sum(max(sum(v) / len(v), 1 - sum(v) / len(v)) for v in by_q.values()) / len(by_q), 4)
                 if by_q else None)
    return {
        "k": sum(sum(v) for v in by_q.values()), "n": sum(times),
        "k_q": sum(any(v) for v in by_q.values()), "n_q": len(by_q),
        "min_rep": min(times, default=0), "max_rep": max(times, default=0),
        "unstable": sum(any(v) and not all(v) for v in by_q.values()),
        "stability": stability,
    }


def _site(url: str) -> str | None:
    """引用链接归到网站；平台自己的链接和无法解析的链接返回 None。"""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    host = host.removeprefix("www.")
    if not host or any(host == h or host.endswith("." + h) for h in PLATFORM_HOSTS):
        return None
    return host


def _sites(rows: list[dict[str, Any]]) -> tuple[Counter, int]:
    """(网站 -> 引用它的回答数, 带引用的回答数)。"""
    count: Counter = Counter()
    with_cite = 0
    for r in rows:
        hosts = {h for h in map(_site, r["snapshot"].get("cited_urls") or []) if h}
        with_cite += bool(hosts)
        count.update(hosts)
    return count, with_cite


def render_html(rows: list[dict[str, Any]], language: str, brand_name: str, include_sample: bool,
                counts: dict[str, int], collect_round: int | None = None) -> str:
    L = LABELS.get(language, LABELS["zh"])
    natural = [r for r in rows if not is_brand_question(r["question"])]
    branded = [r for r in rows if is_brand_question(r["question"])]
    st, bst = _stats(natural), _stats(branded)
    e = html.escape
    now = datetime.now(timezone.utc).isoformat()

    def show(s: dict[str, Any], key: str) -> str:
        if s[key] is not None:
            return str(s[key])
        return L["acc_note"] if key == "acc" and s["scored"] else L["no_data"]

    overview_rows = "".join(
        f"<tr><td>{e(L[key])}</td><td>{counts[key]}</td><td>{s['scored']}</td>"
        + "".join(f"<td>{e(show(s, k))}</td>" for k in ("avg_score", "mr", "pr", "rs", "acc")) + "</tr>"
        for key, s in (("natural", st), ("branded", bst))
    )

    def rate(k: int, n: int) -> str:
        ci = wilson(k, n)
        return f"{k}/{n} = {k / n:.1%}（{ci[0]:.1%}–{ci[1]:.1%}）" if ci else L["no_data"]

    rel, brel = _reliability(natural), _reliability(branded)
    rel_rows = "".join(
        f"<tr><td>{e(L[key])}</td><td>{e(rate(x['k'], x['n']))}</td><td>{e(rate(x['k_q'], x['n_q']))}</td>"
        f"<td>{x['min_rep'] if x['min_rep'] == x['max_rep'] else str(x['min_rep']) + '–' + str(x['max_rep'])}</td>"
        f"<td>{x['unstable']}</td></tr>"
        for key, x in (("natural", rel), ("branded", brel))
    )

    intent_groups: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for r in rows:
        q = r["question"] or {}
        key = (str(q.get("intent_layer") or "未标注"), is_brand_question(q))
        intent_groups.setdefault(key, []).append(r)
    intent_rows = ""
    for (layer, branded_flag), group in sorted(intent_groups.items()):
        rel_i = _reliability(group)
        stability_txt = f"{rel_i['stability']:.1%}" if rel_i["stability"] is not None else L["no_data"]
        intent_rows += (
            f"<tr><td>{e(layer)}</td><td>{e(L['branded'] if branded_flag else L['natural'])}</td>"
            f"<td>{rel_i['n']}</td><td>{e(rate(rel_i['k'], rel_i['n']))}</td>"
            f"<td>{e(rate(rel_i['k_q'], rel_i['n_q']))}</td><td>{e(stability_txt)}</td></tr>"
        )

    (site_n, cite_n), (site_b, cite_b) = _sites(natural), _sites(branded)
    top = sorted(set(site_n) | set(site_b), key=lambda h: (-site_n[h], -site_b[h], h))[:TOP_SITES]
    if top:
        site_rows = "".join(f"<tr><td>{e(h)}</td><td>{site_n[h]}/{len(natural)}</td>"
                            f"<td>{site_b[h]}/{len(branded)}</td></tr>" for h in top)
        sites_html = (f"<table><tr><th>{e(L['site'])}</th><th>{e(L['natural'])}</th><th>{e(L['branded'])}</th></tr>"
                      f"{site_rows}</table>"
                      f"<p class=\"meta\">{e(L['sites_note'].format(n=cite_n + cite_b, total=len(rows)))}</p>")
    else:
        sites_html = f"<p class=\"meta\">{e(L['no_sites'])}</p>"

    days = sorted(str(r["snapshot"]["collected_at"])[:10] for r in rows if r["snapshot"].get("collected_at"))
    period = (days[0] if days[0] == days[-1] else f"{days[0]} – {days[-1]}") if days else "-"

    def acc_ev(s: dict[str, Any]) -> str:
        return f"支持{s['n_sup']}/反驳{s['n_con']}/未核实{s['n_unv']}（{s['acc_qs']} 条回答）"

    dim_defs = [
        ("MR 提及率", "mr", 0.35, "提及品牌的回答数/有效回答数"),
        ("PR 位次分", "pr", 0.25, "PR=1/log2(rank+1)，未提及=0"),
        ("RS 推荐强度", "rs", 0.25, "rubric rs1：首选1/一般推荐0.7/备选0.4/中性0.2/负面0；未提及=0"),
        ("ACC 准确率", "acc", 0.15, f"不含品牌名：{acc_ev(st)}；含品牌名：{acc_ev(bst)}"),
    ]
    dim_rows = "".join(
        f"<tr><td>{e(name)}</td><td>{e(show(st, key))}</td><td>{e(show(bst, key))}</td><td>{w}</td><td>{e(ev)}</td></tr>"
        for name, key, w, ev in dim_defs
    )

    q_rows = ""
    def order(r: dict[str, Any]) -> tuple:
        return str(r["snapshot"].get("question_id")), r["snapshot"].get("repeat_idx") or 1

    for r in sorted(natural, key=order) + sorted(branded, key=order):
        q = r["question"] or {}
        s = r["snapshot"]
        sc = r["score"] or {}
        dims = sc.get("dimensions", {}) if sc else {}
        mr_d = dims.get("mention", {})
        pr_d = dims.get("rank_pr", {})
        rs_d = dims.get("recommend", {})
        acc_items = sc.get("acc_items", []) if sc else []
        sup = sum(1 for it in acc_items if it.get("verdict") == "supported")
        con = sum(1 for it in acc_items if it.get("verdict") == "contradicted")
        unv = len(acc_items) - sup - con
        rank_txt = (f"{pr_d.get('rank', '-')}"
                    if mr_d.get("score") else "-")
        q_rows += (
            f"<tr><td>{e(str(q.get('text') or s.get('question_id') or ''))}</td>"
            f"<td>{e(L['branded'] if is_brand_question(q) else L['natural'])}</td>"
            f"<td>{s.get('repeat_idx') or 1}</td>"
            f"<td>{'✓' if mr_d.get('score') else '✗'}</td>"
            f"<td>{rank_txt}（{pr_d.get('score', 0)}）</td>"
            f"<td>{e(str(rs_d.get('category', '-')))}（{rs_d.get('score', 0)}）</td>"
            f"<td>{sup}/{con}/{unv}{'（跳过）' if 'acc' not in dims else ''}</td>"
            f"<td>{sc.get('total_score','')}</td><td>{e(str(s.get('_id','')))}</td></tr>"
        )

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
<div class="meta">{e(L['platform'])}: {e(str(rows[0]['snapshot'].get('platform','') if rows else ''))} |
{e(L['channel'])}: {e(str(rows[0]['snapshot'].get('collect_path','') if rows else ''))} |
{e(L['version'])}: {e(str(rows[0]['snapshot'].get('question_set_version','') if rows else ''))} |
{e(L['round'])}: {collect_round or '-'} |
{e(L['collected'])}: {e(period)} |
{e(L['generated_at'])}: {now}</div>
<h2>{e(L['overview'])}</h2>
<table><tr><th>{e(L['group'])}</th><th>{e(L['total_questions'])}</th><th>{e(L['answered'])}</th><th>{e(L['avg_score'])}</th><th>{e(L['mr'])}</th>
<th>{e(L['pr'])}</th><th>{e(L['rs'])}</th><th>{e(L['acc'])}</th></tr>
{overview_rows}</table>
<p class="meta">{e(L['group_note'])}</p>
<p class="meta">{e(L['formula'])}</p>
<h2>{e(L['reliability'])}</h2>
<table><tr><th>{e(L['group'])}</th><th>{e(L['mr_answers'])}</th><th>{e(L['mr_questions'])}</th><th>{e(L['repeats'])}</th><th>{e(L['unstable'])}</th></tr>
{rel_rows}</table>
<p class="meta">{e(L['reliability_note'])}</p>
<p class="meta">{e(L['stability'])}: {e(L['natural'])} {e(str(rel['stability'] if rel['stability'] is not None else L['no_data']))} |
{e(L['branded'])} {e(str(brel['stability'] if brel['stability'] is not None else L['no_data']))}</p>
<h2>{e(L['intent_breakdown'])}</h2>
<table><tr><th>{e(L['intent'])}</th><th>{e(L['group'])}</th><th>{e(L['answered'])}</th><th>{e(L['mr_answers'])}</th><th>{e(L['mr_questions'])}</th><th>{e(L['stability'])}</th></tr>
{intent_rows}</table>
<p class="meta">{e(L['intent_note'])}</p>
<h2>{e(L['sites'])}</h2>
{sites_html}
<h2>{e(L['dimensions'])}</h2>
<table><tr><th>{e(L['dimension'])}</th><th>{e(L['score'])} · {e(L['natural'])}</th><th>{e(L['score'])} · {e(L['branded'])}</th><th>{e(L['weight'])}</th><th>{e(L['evidence'])}</th></tr>
{dim_rows}</table>
<h2>{e(L['per_question'])}</h2>
<table><tr><th>{e(L['question'])}</th><th>{e(L['group'])}</th><th>{e(L['repeat_no'])}</th><th>{e(L['mentioned'])}</th><th>{e(L['rank'])}</th>
<th>{e(L['recommend'])}</th><th>{e(L['acc_detail'])}</th><th>{e(L['total'])}</th><th>{e(L['traceability'])}</th></tr>
{q_rows}</table>
<h2>{e(L['conclusion'])}</h2>
<p>{e(L['llm_pending'])}</p>
<p>规则摘要：不含品牌名的问句 {counts['natural']} 条，有效回答 {st['scored']} 条，{e(L['avg_score'])} {show(st, 'avg_score')}（MR={show(st, 'mr')}、PR={show(st, 'pr')}、RS={show(st, 'rs')}、ACC={show(st, 'acc')}）。含品牌名的问句 {counts['branded']} 条，有效回答 {bst['scored']} 条，单列参考。</p>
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
    html_str = render_html(rows, lang, brand_name, include_sample,
                           question_counts(question_set_version, product_id, rows), collect_round)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = f"run-{question_set_version}-{platform}-{stamp}"
    html_path = REPORT_DIR / f"{run_id}.html"
    html_path.write_text(html_str, encoding="utf-8")

    pdf_path: Path | None = None
    pdf_note = "未生成"
    if make_pdf:
        pdf_path, pdf_note = html_to_pdf(html_path, REPORT_DIR / f"{run_id}.pdf")

    col("report_runs").insert_one({
        "run_id": run_id,
        "question_set_version": question_set_version,
        "platform": platform,
        "collect_path": "c_web",
        "rule_version": RULE_VERSION,
        "language": lang,
        "brand": brand_name,
        "include_sample": include_sample,
        "html_path": str(html_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_note": pdf_note,
        "row_count": len(rows),
        "collect_round": collect_round,
        "product_id": product_id,
        "published": False,
        "published_at": None,
        "published_by": None,
        "created_at": datetime.now(timezone.utc),
    })
    return {
        "run_id": run_id,
        "html_path": str(html_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_note": pdf_note,
        "row_count": len(rows),
        "language": lang,
    }