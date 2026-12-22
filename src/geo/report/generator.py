"""报表生成器（M1）。

- 先输出 HTML（可本地验证）；PDF 用 playwright page.pdf()，浏览器未装则跳过并标「未验证」。
- 仅消费 collect_path=c_web 且 scoring_eligible=true 的快照；默认排除示例数据（is_sample）。
- 结论区 M1 用规则化摘要；LLM 结论撰写留接口（端点连通性未验证 R-05）。
"""
from __future__ import annotations

import html
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import get_settings
from ..db import col
from ..scoring.engine import RULE_VERSION
from ..utils.soft_delete import live

# generator.py 位于 src/geo/report/，parents[3] 到项目根 GEO/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = PROJECT_ROOT / "artifacts" / "reports"

LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "title": "GEO 评测报表",
        "overview": "总览",
        "total_questions": "问句数",
        "avg_score": "GEO综合分",
        "mr": "提及率 MR",
        "pr": "位次分 PR",
        "rs": "推荐强度 RS",
        "acc": "准确率 ACC",
        "acc_note": "全部跳过",
        "formula": "GEO综合分 = 0.35·MR + 0.25·PR + 0.25·RS + 0.15·ACC；单题缺 ACC 事实点时该维度跳过、按参与权重归一化（/0.85）。",
        "dimensions": "维度汇总（r4）",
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
        "version": "问句集版本",
        "brand": "品牌",
        "llm_pending": "LLM 结论撰写待端点验证（R-05），当前为规则化摘要。",
    },
    "en": {
        "title": "GEO Evaluation Report",
        "overview": "Overview",
        "total_questions": "Questions",
        "avg_score": "GEO Score",
        "mr": "MR Mention",
        "pr": "PR Rank",
        "rs": "RS Recommend",
        "acc": "ACC Accuracy",
        "acc_note": "all skipped",
        "formula": "GEO = 0.35·MR + 0.25·PR + 0.25·RS + 0.15·ACC; per-question ACC skipped when no facts (normalized by participating weights, /0.85).",
        "dimensions": "Dimensions (r4)",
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
        "version": "Question Set",
        "brand": "Brand",
        "llm_pending": "LLM conclusion pending endpoint verification (R-05); rule-based summary shown.",
    },
}


def collect_run_data(question_set_version: str, platform: str, include_sample: bool = False,
                     product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    """联查 questions + eval_snapshots + scores。默认排除示例数据。"""
    query: dict[str, Any] = {
        "question_set_version": question_set_version,
        "platform": platform,
        "collect_path": "c_web",
        "scoring_eligible": True,
        "product_id": product_id,
    }
    if not include_sample:
        query["is_sample"] = {"$ne": True}
    snaps = list(col("eval_snapshots").find(live(query)))
    qcoll, scoll = col("questions"), col("scores")
    rows: list[dict[str, Any]] = []
    for s in snaps:
        q = qcoll.find_one(live({"question_set_version": question_set_version,
                                 "question_id": s.get("question_id")}))
        sc = scoll.find_one({"snapshot_id": s.get("_id"), "rule_version": RULE_VERSION})
        rows.append({"question": q, "snapshot": s, "score": sc})
    return rows


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """r4 四维聚合：MR/PR/RS/ACC + GEO 综合分（与打分口径一致）。"""
    scored = [r for r in rows if r["score"]]
    n = len(rows)
    totals = [r["score"]["total_score"] for r in scored]

    def dim_avg(key: str) -> float:
        vals = [(r["score"].get("dimensions", {}).get(key) or {}).get("score", 0.0) for r in scored]
        return round(sum(vals) / len(vals), 4) if vals else 0.0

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
        "total": n,
        "scored": len(scored),
        "avg_score": round(sum(totals) / len(totals), 4) if totals else 0.0,
        "mr": mr, "pr": pr, "rs": rs, "acc": acc,
        "acc_qs": acc_qs, "n_sup": n_sup, "n_con": n_con, "n_unv": n_unv,
    }


def render_html(rows: list[dict[str, Any]], language: str, brand_name: str, include_sample: bool) -> str:
    L = LABELS.get(language, LABELS["zh"])
    st = _stats(rows)
    e = html.escape
    now = datetime.now(timezone.utc).isoformat()

    acc_str = st["acc"] if st["acc"] is not None else L["acc_note"]
    dim_defs = [
        ("MR 提及率", st["mr"], 0.35, f"提及品牌题数/总题数 · 参与 {st['total']} 题"),
        ("PR 位次分", st["pr"], 0.25, "PR=1/log2(rank+1)，未提及=0 · 参与 {} 题".format(st["total"])),
        ("RS 推荐强度", st["rs"], 0.25, "rubric rs1：首选1/一般推荐0.7/备选0.4/中性0.2/负面0 · 参与 {} 题".format(st["total"])),
        ("ACC 准确率", acc_str, 0.15,
         f"支持{st['n_sup']}/反驳{st['n_con']}/未核实{st['n_unv']} · 参与 {st['acc_qs']} 题"),
    ]
    dim_rows = "".join(
        f"<tr><td>{e(name)}</td><td>{sc}</td><td>{w}</td><td>{e(ev)}</td></tr>"
        for name, sc, w, ev in dim_defs
    )

    q_rows = ""
    for r in rows:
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
            f"<tr><td>{e(str(q.get('text','')))}</td>"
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
{e(L['version'])}: {e(str(rows[0]['snapshot'].get('question_set_version','') if rows else ''))} |
{e(L['generated_at'])}: {now}</div>
<h2>{e(L['overview'])}</h2>
<table><tr><th>{e(L['total_questions'])}</th><th>{e(L['avg_score'])}</th><th>{e(L['mr'])}</th>
<th>{e(L['pr'])}</th><th>{e(L['rs'])}</th><th>{e(L['acc'])}</th></tr>
<tr><td>{st['total']}</td><td>{st['avg_score']}</td><td>{st['mr']}</td>
<td>{st['pr']}</td><td>{st['rs']}</td><td>{acc_str}</td></tr></table>
<p class="meta">{e(L['formula'])}</p>
<h2>{e(L['dimensions'])}</h2>
<table><tr><th>{e(L['dimension'])}</th><th>{e(L['score'])}</th><th>{e(L['weight'])}</th><th>{e(L['evidence'])}</th></tr>
{dim_rows}</table>
<h2>{e(L['per_question'])}</h2>
<table><tr><th>{e(L['question'])}</th><th>{e(L['mentioned'])}</th><th>{e(L['rank'])}</th>
<th>{e(L['recommend'])}</th><th>{e(L['acc_detail'])}</th><th>{e(L['total'])}</th><th>{e(L['traceability'])}</th></tr>
{q_rows}</table>
<h2>{e(L['conclusion'])}</h2>
<p>{e(L['llm_pending'])}</p>
<p>规则摘要：共 {st['total']} 条问句，GEO综合分 {st['avg_score']}（MR={st['mr']}、PR={st['pr']}、RS={st['rs']}、ACC={acc_str}）。</p>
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
    brand_name: str = "华为手机",
    include_sample: bool = False,
    make_pdf: bool = False,
    product_id: str = "p-huawei-phone",
) -> dict[str, Any]:
    """生成报表：HTML 必出；PDF 可选（未验证则标注）。写 report_runs。"""
    lang = language or get_settings().report_language
    rows = collect_run_data(question_set_version, platform, include_sample=include_sample,
                            product_id=product_id)
    html_str = render_html(rows, lang, brand_name, include_sample)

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
        "language": lang,
        "brand": brand_name,
        "include_sample": include_sample,
        "html_path": str(html_path),
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_note": pdf_note,
        "row_count": len(rows),
        "product_id": product_id,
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