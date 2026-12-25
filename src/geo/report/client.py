"""客户版报表：给企业管理者看的一页纸。

只放客户点开原始回答就能核对的内容：提及率、有提及的问题、人工确认过的错误说法、来源网站、说明。
综合分、位次、推荐和准确率靠模型判断，评测集达标前只留在内部版（docs/05 第 8 节）。
生成后是草稿，管理员审核通过，客户才看得到（review.py）。
"""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from typing import Any

from ..collector.platforms import API, PLATFORMS, channel_of, platform_label
from ..db import col
from ..publish.records import registered
from ..utils.product_match import brand_config, find_mentions, product_name
from ..utils.snapshots import STRATEGIES, group_of, is_brand_question, is_core, is_manual, latest_round
from ..utils.soft_delete import audit, live
from ..utils.stats import per_hundred, percent, tally, wilson
from ..verify import queue
from . import generator
from .mistakes import client_html
from .sources import MIN_ASKED, count_sites, has_source_info, resident_sites, site

SMALL_SAMPLE = 20  # 问题数低于这个值就提示样本小（PRD 03 第 4 节）
TOP_SITES = 15
CN = timezone(timedelta(hours=8))

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f5f5f7;color:#1d1d1f;line-height:1.65;font-size:16px;
 font-family:-apple-system,system-ui,'PingFang SC','Hiragino Sans GB','Microsoft YaHei','Noto Sans CJK SC',sans-serif}
main{max-width:820px;margin:0 auto;padding:40px 24px 56px}
.meta,.note{color:#5f5f66;font-size:14px}
.brand{font-weight:600;font-size:15px}
h1{font-size:30px;line-height:1.35;letter-spacing:-.02em;margin:14px 0 24px;font-weight:600;text-wrap:balance}
h2{font-size:20px;margin:0 0 6px;font-weight:600}
section{background:#fff;border:1px solid #e3e3e8;border-radius:16px;padding:24px 28px;margin-bottom:16px}
.k{font-size:15px;color:#5f5f66}
.big{font-size:72px;line-height:1.1;font-weight:600;letter-spacing:-.03em;margin:2px 0 4px}
.mid{font-size:34px;line-height:1.2;font-weight:600;letter-spacing:-.02em;margin:2px 0 4px}
.none{font-size:34px;font-weight:600;margin:6px 0}
.plain{font-size:18px;margin:0 0 4px}
.small{font-size:16px;margin:0 0 4px}
p{margin:0 0 8px}
.scale{position:relative;height:10px;border-radius:5px;background:#ececf0;margin:16px 0 4px}
.scale i{position:absolute;top:0;bottom:0;border-radius:5px;background:#a9cdf0;min-width:6px}
.scale b{position:absolute;top:-4px;width:18px;height:18px;margin-left:-9px;border-radius:50%;background:#0066cc;
 border:3px solid #fff}
.ends{display:flex;justify-content:space-between;color:#5f5f66;font-size:12px;margin-bottom:14px}
.warn{display:inline-block;background:#fff4d6;color:#6b4a00;border-radius:8px;padding:4px 12px;font-size:14px;margin-bottom:12px}
table{width:100%;border-collapse:collapse;margin:12px 0 8px;font-size:15px}
th{text-align:left;color:#5f5f66;font-weight:500;font-size:13px;padding:6px 12px 6px 0;border-bottom:1px solid #d9d9df}
td{padding:9px 12px 9px 0;border-bottom:1px solid #ededf1;vertical-align:top;overflow-wrap:anywhere}
td.num{white-space:nowrap}
ul{margin:8px 0 0;padding-left:20px}
li{margin-bottom:6px}
@media(max-width:560px){main{padding:24px 16px 40px}h1{font-size:23px;margin-bottom:18px}section{padding:20px 18px}
 .big{font-size:56px}.mid{font-size:28px}.plain{font-size:17px}table{font-size:13px}th,td{padding-right:8px}}
@page{size:A4;margin:14mm}
@media print{body{background:#fff;font-size:13px;-webkit-print-color-adjust:exact;print-color-adjust:exact}
 main{max-width:none;padding:0}h1{font-size:24px;margin:10px 0 16px}section{padding:16px 20px;margin-bottom:10px}
 .big{font-size:54px}.mid{font-size:26px}.plain{font-size:15px}table{font-size:13px}
 .keep,tr,li{break-inside:avoid}h2{break-after:avoid}}
"""


def _times(k: int, n: int, unit: str) -> str:
    lo, hi = per_hundred(wilson(k, n))
    return f"100 {unit}里大约 {lo} 到 {hi} {unit}"


def _period(rows: list[dict[str, Any]]) -> str:
    """采集起止日期，按北京时间。库里读出来的时间是 UTC，但不带时区标记。"""
    days = sorted({(at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(CN).date()
                   for r in rows if (at := r["snapshot"].get("collected_at"))})
    if not days:
        return ""
    a, b = days[0], days[-1]
    end = "" if a == b else f"至{b.day}日" if (a.year, a.month) == (b.year, b.month) else f"至{b.year}年{b.month}月{b.day}日"
    return f"{a.year}年{a.month}月{a.day}日{end}"


def _asked(s: dict[str, int]) -> str:
    lo, hi = s["min_rep"], s["max_rep"]
    if lo == hi:
        return "每个问题只问了 1 次" if lo == 1 else f"每个问题问了 {lo} 次"
    return f"每个问题问了 {lo} 到 {hi} 次"


def _engine(platform: str) -> str:
    """平台名，英文名两边留空格。"""
    name = PLATFORMS[platform]["name"]
    return f" {name} " if name.isascii() else name


def _headline(s: dict[str, int], brand: str, engine: str) -> str:
    if not s["n"]:
        return f"没写品牌名的问题，这一轮都没有拿到回答，暂时看不出{engine}会不会提到「{brand}」。"
    asked = f"问{engine.rstrip()} {s['n_q']} 个没写品牌名的问题，"
    if not s["k"]:
        return f"{asked}{s['n']} 个回答都没有提到「{brand}」。"
    if s["k"] == s["n"]:
        return f"{asked}{s['n']} 个回答都提到了「{brand}」。"
    return f"{asked}{percent(s['k'], s['n'])} 的回答提到了「{brand}」。"


def _rate_html(s: dict[str, int]) -> str:
    if not s["n"]:
        return ("<section class='keep'><div class='k'>提及率</div><div class='none'>没有数据</div>"
                "<p class='note'>没有拿到不带品牌名的问题的回答，所以不给数字。</p></section>")
    lo, hi = wilson(s["k"], s["n"])
    rate = s["k"] / s["n"]
    warn = (f"<div class='warn'>只有 {s['n_q']} 个问题，样本小，数字仅供参考</div>"
            if s["n_q"] < SMALL_SAMPLE else "")
    return f"""<section class="keep">
<div class="k">提及率：有多少回答提到了品牌</div>
<div class="big">{percent(s['k'], s['n'])}</div>
<p class="plain">用同样的问题再问，{_times(s['k'], s['n'], '次')}会提到。</p>
<div class="scale" role="img" aria-label="大约在 {lo:.0%} 到 {hi:.0%} 之间"><i style="left:{lo:.1%};width:{hi - lo:.1%}"></i><b style="left:{rate:.1%}"></b></div>
<div class="ends"><span>0</span><span>浅蓝色是可能的范围，圆点是这次的结果</span><span>100%</span></div>
{warn}
<p class="note">依据：{s['n_q']} 个问题，{_asked(s)}，共 {s['n']} 个回答，其中 {s['k']} 个提到。</p>
</section>
<section class="keep">
<div class="k">有提及的问题：只要有一次提到就算</div>
<div class="mid">{percent(s['k_q'], s['n_q'])}</div>
<p class="small">{s['n_q']} 个问题里有 {s['k_q']} 个。换一批类似的问题，{_times(s['k_q'], s['n_q'], '个')}会提到。</p>
</section>"""


def _searched(platform: str) -> bool:
    return PLATFORMS[platform]["sources"] == "searched"


def _sources_html(rows: list[dict[str, Any]], own_sites: set[str], searched: bool) -> str:
    """searched：平台只给出搜到的网页，不能写成引用（docs/27 §6.3）。"""
    title, did = ("AI 搜到了哪些网站", "搜到") if searched else ("回答参考了哪些网站", "参考")
    known = [r for r in rows if has_source_info(r)]
    count, with_links = count_sites(known)
    if not count:
        return (f"<section class='keep'><h2>{title}</h2><p>没有来源数据。</p>"
                "<p class='note'>这一轮的回答里没有拿到来源网页，所以不做判断。</p></section>")
    e = html.escape

    def registered(h: str) -> str:
        return "登记过" if h in own_sites else "没有登记"
    resident = resident_sites(known)
    judged = [q for q in resident if q["judged"]]
    in_questions: dict[str, int] = {}
    for q in judged:
        for h, _ in q["sites"]:
            in_questions[h] = in_questions.get(h, 0) + 1
    top = sorted(count, key=lambda h: (-in_questions.get(h, 0), -count[h], h))[:TOP_SITES]
    site_rows = "".join(
        f"<tr><td>{e(h)}</td><td class='num'>{count[h]} 次</td>"
        f"<td class='num'>{str(in_questions.get(h, 0)) + ' 个问题' if judged else '不判断'}</td>"
        f"<td class='num'>{registered(h)}</td></tr>" for h in top)
    more = f"共 {len(count)} 个网站，只列前 {TOP_SITES} 个。" if len(count) > TOP_SITES else ""

    if not judged:
        detail = f"<p>每个问题问的次数不到 {MIN_ASKED} 次，看不出哪些网站会反复出现，所以不判断。</p>"
    elif not in_questions:
        detail = f"<p>没有反复出现的网站：同一个问题每次{did}的网站都不一样。</p>"
    else:
        listed = [(q["question"], "".join(f"<div>{e(h)} {n}/{q['asked']}，{registered(h)}</div>" for h, n in q["sites"]))
                  for q in judged if q["sites"]]
        detail = (f"<table><tr><th>问题</th><th>反复{did}的网站（出现次数/回答次数，有没有登记过品牌内容）</th></tr>"
                  + "".join(f"<tr><td>{e(q)}</td><td>{hosts}</td></tr>" for q, hosts in listed) + "</table>"
                  "<p class='note'>没有登记，只说明投放登记里没有这个网站的链接，不等于上面没有品牌的内容。</p>")
    return f"""<section>
<h2>{title}</h2>
<p class="note">只算没写品牌名的问题。{len(known)} 个回答里，{with_links} 个{"有搜到的网页" if searched else "给出了参考链接"}。{more}{"这个平台只给出搜到的网页，不等于回答引用了。" if searched else ""}</p>
<table><tr><th>网站</th><th>{"搜到过" if searched else "被引用"}</th><th>反复出现</th><th>品牌内容</th></tr>{site_rows}</table>
<p class="note">品牌内容：看投放登记里有没有这个网站的链接。没登记过的内容，这里看不出来。</p>
</section>
<section>
<h2>常驻来源：反复出现的网站</h2>
<p class="note">同一个问题问好几次，八成以上的回答都{did}的网站。考虑在哪里发内容时，可以先看这些网站。</p>
{detail}
</section>"""


def _branded_html(s: dict[str, int], brand: str) -> str:
    if not s["n"]:
        return ""
    return f"""<section class="keep">
<h2>问题里已经写了「{html.escape(brand)}」的，单独看</h2>
<p>{s['n_q']} 个问题，{s['n']} 个回答里有 {s['k']} 个提到，{_times(s['k'], s['n'], '次')}。</p>
<p class="note">问题里写了品牌名，回答几乎都会提到，所以没有算进上面的提及率。</p>
</section>"""


def _apart_html(groups: dict[str, dict[str, int]]) -> str:
    """消费者场景、结构化提问：单独出数，不和主数字相加。"""
    if not groups:
        return ""
    lines = "".join(f"<p>{STRATEGIES[k]}：{s['n_q']} 个问题，{s['n']} 个回答里有 {s['k']} 个提到，{_times(s['k'], s['n'], '次')}。</p>" for k, s in groups.items())
    return f"""<section class="keep">
<h2>换一种问法，单独看</h2>
{lines}
<p class="note">这些问题写明了用户的情况，或者指定了回答的格式，和平时随口问的不一样，所以没有算进上面的提及率。</p>
</section>"""


def _notes_html(s: dict[str, int], total: int, period: str, platform: str, collect_round: int,
                words: list[str], exclude: list[str], by_hand: bool) -> str:
    def quoted(names: list[str]) -> str:
        return html.escape("".join(f"「{w}」" for w in names))

    engine = html.escape(_engine(platform))
    if channel_of(platform) == API:
        how = f"通过{engine}官方接口提问。在它的 App 或网页里直接问，回答可能不一样。"
    elif by_hand:
        how = f"人工录入，由人在{engine}网页版里提问，再把回答录进系统。"
    else:
        how = f"在{engine}网页版里逐个提问。"
    notes = [
        f"采集时间：{period}（北京时间），第 {collect_round} 轮。" if period else "采集时间：这一轮没有拿到回答。",
        f"提问方式：{how}每个 AI 平台单独出一份报告，数字不能相加。",
        # 其余的可能是这一轮没问（快速模式、后来加的题），分不清，不能都说成没拿到
        f"问题：题库里有 {total} 个不带品牌名的问题，这一轮 {s['n_q']} 个拿到了回答。"
        + ("其余的没有问，或没拿到回答，都不计入，也不算“没提到”。" if total > s["n_q"] else ""),
        f"怎么算提到：回答里出现{quoted(words)}就算，不管是夸还是批评。"
        + (f"只出现在{quoted(exclude)}里的不算。" if exclude else ""),
        "为什么给范围：AI 每次回答不完全一样，问的次数有限，所以给出 95% 把握的范围，不只给一个数。"
        + (f"这一轮有 {s['unstable']} 个问题，有时提到、有时没提到。" if s["unstable"] else ""),
        "来源网站：只算没写品牌名的问题，" + ("只统计提问时搜到的网页，同一个回答里同一网站出现多次只算一次。" if _searched(platform)
                                            else "只统计回答里给出的链接，同一个回答引用同一网站多次只算一次。"),
        "局限：AI 会不断更新，回答也可能受账号和地区影响。本报告只说明采集这几天的情况，不构成效果承诺。",
    ]
    return ("<section><h2>说明</h2><ul>" + "".join(f"<li>{n}</li>" for n in notes) + "</ul></section>")


def render(rows: list[dict[str, Any]], *, brand: str, words: list[str], exclude: list[str], platform: str,
           collect_round: int, total_questions: int, own_sites: set[str],
           reviewed: list[dict[str, Any]]) -> tuple[str, dict[str, int]]:
    """返回 (页面, 不含品牌名问题的计数)。提及按品牌写法直接在回答里找，不用模型，也不依赖打分。"""
    def count(group: list[dict[str, Any]]) -> dict[str, int]:
        return tally((r["snapshot"].get("question_id"),
                      bool(find_mentions(r["snapshot"]["raw_answer_full"], words, exclude))) for r in group)

    natural = [r for r in rows if is_core(r["question"])]
    s = count(natural)
    branded = count([r for r in rows if is_brand_question(r["question"])])
    apart = {k: count(g) for k in generator.APART if (g := [r for r in rows if group_of(r["question"]) == k])}
    e, period, by_hand = html.escape, _period(rows), any(is_manual(r["snapshot"]) for r in rows)
    title = f"{e(brand)} · AI 回答提及报告"
    meta = " · ".join(filter(None, [platform_label(platform), f"{period}采集" if period else "", f"第 {collect_round} 轮",
                                 "人工录入" if by_hand else ""]))
    page = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{CSS}</style></head><body><main>
<div class="brand">{title}</div>
<div class="meta">{e(meta)}</div>
<h1>{e(_headline(s, brand, _engine(platform)))}</h1>
{_rate_html(s)}
{client_html(reviewed, answered=bool(rows))}
{_sources_html(natural, own_sites, _searched(platform))}
{_branded_html(branded, brand)}
{_apart_html(apart)}
{_notes_html(s, total_questions, period, platform, collect_round, words, exclude, by_hand)}
</main></body></html>"""
    return page, s


def generate_client_report(version: str, platform: str, *, product_id: str, collect_round: int | None = None,
                           actor: dict[str, Any] | None = None) -> dict[str, Any]:
    """为一个平台的一轮采集生成客户版，状态是草稿。示例数据一律不进客户版。

    unreviewed：这一轮还有几条判为矛盾、没人复核或在等重新打分。只在这里告诉操作的人，不写进报表和记录。
    """
    brand = product_name(product_id)
    words, exclude = brand_config(product_id)
    collect_round = collect_round or latest_round(version, platform, product_id) or 1
    rows = generator.collect_run_data(version, platform, product_id=product_id, collect_round=collect_round)
    own = {site(d.get("published_url") or "") for d in col("publish_records").find(registered({"product_id": product_id}))}
    checked = queue.entries({"product_id": product_id, "question_set_version": version, "platform": platform,
                             "collect_round": collect_round})
    page, summary = render(rows, reviewed=checked, brand=brand, words=words, exclude=exclude, platform=platform,
                           collect_round=collect_round, own_sites=own - {None},
                           total_questions=generator.question_counts(version, product_id, rows)["natural"])

    generator.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = generator.new_run_id(f"client-{platform}")
    path = generator.REPORT_DIR / f"{run_id}.html"
    path.write_text(page, encoding="utf-8")
    col("report_runs").insert_one({
        "run_id": run_id, "audience": "client",
        "review": {"status": "draft", "by": None, "at": None, "note": ""},
        "question_set_version": version, "platform": platform, "language": "zh", "brand": brand,
        "include_sample": False, "html_path": str(path), "pdf_path": None, "row_count": len(rows),
        "collect_round": collect_round, "product_id": product_id, "summary": summary,
        "manual": any(is_manual(r["snapshot"]) for r in rows),
        "created_at": datetime.now(timezone.utc),
    })
    audit("create_client_report", actor=actor, target=run_id, detail={"platform": platform, "round": collect_round})
    return {"run_id": run_id, "html_path": str(path), "row_count": len(rows),
            "unreviewed": sum(e["status"] in ("pending", "waiting") for e in checked)}
