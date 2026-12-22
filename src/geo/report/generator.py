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
        "avg_score": "平均总分",
        "mention_rate": "品牌提及率",
        "avg_rank": "平均位次",
        "cite_rate": "引用率",
        "sentiment_dist": "情感分布",
        "dimensions": "维度明细",
        "dimension": "维度",
        "score": "得分",
        "weight": "权重",
        "evidence": "依据（追溯）",
        "per_question": "问句级明细",
        "question": "问句",
        "mentioned": "提及",
        "rank": "位次",
        "sentiment": "情感",
        "cited": "引用",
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
        "avg_score": "Avg Score",
        "mention_rate": "Mention Rate",
        "avg_rank": "Avg Rank",
        "cite_rate": "Cite Rate",
        "sentiment_dist": "Sentiment",
        "dimensions": "Dimensions",
        "dimension": "Dimension",
        "score": "Score",
        "weight": "Weight",
        "evidence": "Evidence",
        "per_question": "Per-question Detail",
        "question": "Question",
        "mentioned": "Mentioned",
        "rank": "Rank",
        "sentiment": "Sentiment",
        "cited": "Cited",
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
    scored = [r for r in rows if r["score"]]
    totals = [r["score"]["total_score"] for r in scored]
    mentioned = [r["snapshot"].get("mentions_brand") for r in rows]
    ranks = [r["snapshot"].get("brand_rank") for r in rows if r["snapshot"].get("brand_rank") is not None]
    cited = [bool(r["snapshot"].get("cited_urls")) for r in rows]
    senti: dict[str, int] = {}
    for r in rows:
        v = r["snapshot"].get("sentiment") or "unknown"
        senti[v] = senti.get(v, 0) + 1
    return {
        "total": len(rows),
        "avg_score": round(sum(totals) / len(totals), 3) if totals else 0.0,
        "mention_rate": round(sum(1 for m in mentioned if m) / len(mentioned), 3) if mentioned else 0.0,
        "avg_rank": round(sum(ranks) / len(ranks), 2) if ranks else None,
        "cite_rate": round(sum(1 for c in cited if c) / len(cited), 3) if cited else 0.0,
        "sentiment": senti,
    }


def render_html(rows: list[dict[str, Any]], language: str, brand_name: str, include_sample: bool) -> str:
    L = LABELS.get(language, LABELS["zh"])
    st = _stats(rows)
    e = html.escape
    now = datetime.now(timezone.utc).isoformat()

    dim_rows = ""
    if rows and rows[0]["score"]:
        for name, d in rows[0]["score"]["dimensions"].items():
            dim_rows += (
                f"<tr><td>{e(name)}</td><td>{d['score']}</td><td>{d['weight']}</td>"
                f"<td>{e(str(d['evidence']))}</td></tr>"
            )

    q_rows = ""
    for r in rows:
        q = r["question"] or {}
        s = r["snapshot"]
        sc = r["score"] or {}
        q_rows += (
            f"<tr><td>{e(str(q.get('text','')))}</td>"
            f"<td>{s.get('mentions_brand')}</td><td>{s.get('brand_rank')}</td>"
            f"<td>{e(str(s.get('sentiment','')))}</td><td>{bool(s.get('cited_urls'))}</td>"
            f"<td>{sc.get('total_score','')}</td><td>{e(str(s.get('_id','')))}</td></tr>"
        )

    watermark = (
        f"<div class='wm'>{e(L['watermark_sample'])}</div>" if include_sample else ""
    )
    senti_str = ", ".join(f"{k}:{v}" for k, v in st["sentiment"].items())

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
<table><tr><th>{e(L['total_questions'])}</th><th>{e(L['avg_score'])}</th><th>{e(L['mention_rate'])}</th>
<th>{e(L['avg_rank'])}</th><th>{e(L['cite_rate'])}</th><th>{e(L['sentiment_dist'])}</th></tr>
<tr><td>{st['total']}</td><td>{st['avg_score']}</td><td>{st['mention_rate']}</td>
<td>{st['avg_rank']}</td><td>{st['cite_rate']}</td><td>{e(senti_str)}</td></tr></table>
<h2>{e(L['dimensions'])}</h2>
<table><tr><th>{e(L['dimension'])}</th><th>{e(L['score'])}</th><th>{e(L['weight'])}</th><th>{e(L['evidence'])}</th></tr>
{dim_rows}</table>
<h2>{e(L['per_question'])}</h2>
<table><tr><th>{e(L['question'])}</th><th>{e(L['mentioned'])}</th><th>{e(L['rank'])}</th>
<th>{e(L['sentiment'])}</th><th>{e(L['cited'])}</th><th>{e(L['total'])}</th><th>{e(L['traceability'])}</th></tr>
{q_rows}</table>
<h2>{e(L['conclusion'])}</h2>
<p>{e(L['llm_pending'])}</p>
<p>规则摘要：共 {st['total']} 条问句，平均总分 {st['avg_score']}，提及率 {st['mention_rate']}，引用率 {st['cite_rate']}。</p>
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