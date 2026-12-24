#!/usr/bin/env python3
"""独立重数「分析 › 来源」：直接从快照数每个问题在每家 AI 上引用过哪些网站和网页，再和接口结果逐项比。

用法：
    python tools/recount_sources.py 产品编号                 只重数，打印每个平台的网站次数
    python tools/recount_sources.py 产品编号 去哪发.json     和接口 GET /api/where 的返回比，有不一样的逐条列出

数数的部分不引用 src/ 里的代码：它的用途就是核对系统数得对不对，两边必须各写各的。只有连数据库用 geo.db。
规则见 docs/05 §13。只读，不改数据库。tests/test_where.py 用随机造的虚构数据对账。
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from recompute_visibility import mentioned  # noqa: E402  # 同样是独立写的，不引用 src/

CHANNEL = {"doubao": "c_web", "deepseek_api": "official_api", "qwen_api": "official_api", "deepseek_web": "c_web", "qwen_web": "c_web",
           "wenxin_web": "c_web", "yuanbao_web": "c_web", "kimi_web": "c_web"}
BY_HAND = ("deepseek_web", "qwen_web", "wenxin_web", "yuanbao_web", "kimi_web")  # 只能手动导入，没导过就不列
TRACKERS = re.compile(r"^(utm_.*|spm|spm_id_from|vd_source|gclid|fbclid|msclkid|bd_vid)$", re.I)
URL = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*)://(?:[^/?#]*@)?([^/?#:]+)(?::([0-9]*))?([^?#]*)(?:\?([^#]*))?(?:#(.*))?$", re.S)


def spell(text):
    """中文写成 % 编码，已经是 % 编码的统一成大写。"""
    out = []
    for piece in re.split(r"(%[0-9A-Fa-f]{2})", text):
        out.append(piece.upper() if re.fullmatch(r"%[0-9A-Fa-f]{2}", piece)
                   else re.sub(r"[^\x00-\x7f]", lambda m: "".join(f"%{b:02X}" for b in m[0].encode("utf-8", "replace")), piece))
    return "".join(out)


def split_url(url):
    """(不带 www. 的域名, 归并手机版以后的域名, 网页的标识)；不算来源的返回 None。"""
    m = URL.match(url)
    if not m:
        return None
    scheme, host, port, path, query, anchor = (x or "" for x in m.groups())
    scheme, host = scheme.lower(), host.lower()
    if host.startswith("www."):
        host = host[4:]
    if re.search(r"(^|\.)doubao\.com$", host):
        return None
    main = re.sub(r"^(m|wap)\.(?=[^.]+\.)", "", host)
    while path.endswith("/"):
        path = path[:-1]
    kept = []
    for part in query.split("&"):
        if part and not TRACKERS.match(part.partition("=")[0]):
            kept.append(part)
    anchor = re.sub(r":~:.*$", "", anchor, flags=re.S)
    if re.search(r"[^\w\-.:%]", anchor) is None:
        anchor = ""
    web = scheme in ("http", "https")
    if (scheme, port) in (("http", "80"), ("https", "443")):
        port = ""
    return host, main, " ".join(["web" if web else scheme, main if path else host, port, spell(path), spell("&".join(kept)), spell(anchor)])


def site_name(main, owners):
    """登记过的网站编号；没登记过就是域名本身。owners 是 [(域名, 编号)]，几个都对得上时取最长的。"""
    hit = [(len(d), sid) for d, sid in owners if main == d or main.endswith("." + d)]
    return max(hit)[1] if hit else main


def last_finished_round(snaps, jobs):
    rounds = {s.get("collect_round") or 1 for s in snaps}
    for r in list(rounds):
        states = [j["status"] for j in jobs if j["collect_round"] == r]
        if any(s in ("queued", "running", "paused") for s in states) or states and all(s == "cancelled" for s in states):
            rounds.discard(r)
    return max(rounds) if rounds else None


def recount(db, product_id, version="formal"):
    scope = {"product_id": product_id, "question_set_version": version}
    product = db["products"].find_one({"product_id": product_id})
    match = product.get("match") or {}
    words = [product["name"], *(match.get("names") or []), *(match.get("aliases") or [])]
    owners = [(d, p["_id"]) for p in db["site_profiles"].find() for d in p["domains"]]
    jobs = [j for j in db["collect_jobs"].find(scope) if not j.get("kind") and j["status"] != "pending"]
    questions = {}
    for q in db["questions"].find({"product_id": product_id}):
        questions.setdefault((q["question_id"], q["question_set_version"]), []).append(q)
    alive = {qid: any(not q.get("deleted_at") for q in qs) for (qid, v), qs in questions.items() if v == version}
    cells = {qid: {} for qid, ok in alive.items() if ok and any(q.get("frozen") for q in questions[qid, version])}

    platforms, totals = {}, {}
    for platform, channel in CHANNEL.items():
        snaps = [s for s in db["eval_snapshots"].find({**scope, "platform": platform}) if not s.get("deleted_at") and not s.get("is_sample")]
        if platform in BY_HAND and not snaps:
            continue
        rnd = last_finished_round(snaps, [j for j in jobs if j["platform"] == platform])
        platforms[platform] = {"round": rnd, "asked": 0, "known": 0}
        for s in snaps:
            qid = s["question_id"]
            if ((s.get("collect_round") or 1) != rnd or s.get("collect_path") != channel or not s.get("scoring_eligible")
                    or not s["raw_answer_full"].strip() or not alive.get(qid, True)):
                continue
            c = cells.setdefault(qid, {}).setdefault(platform, {"asked": 0, "known": 0, "mentioned": 0, "sites": {}, "pages": {}})
            c["asked"] += 1
            platforms[platform]["asked"] += 1
            c["mentioned"] += mentioned(s["raw_answer_full"], words, match.get("exclude") or [])
            seen = [x for x in map(split_url, s.get("cited_urls") or []) if x]
            status = s.get("cited_urls_status")
            if status == "unavailable" or not status and not seen:  # 没拿到来源，或者早期没记状态、也没有链接：看不出有没有引用
                continue
            c["known"] += 1
            platforms[platform]["known"] += 1
            for site in {site_name(main, owners) for _, main, _ in seen}:
                c["sites"][site] = c["sites"].get(site, 0) + 1
                totals.setdefault(site, {}).setdefault(platform, 0)
                totals[site][platform] += 1
            for page in {(site_name(main, owners), key) for _, main, key in seen}:
                c["pages"][page] = c["pages"].get(page, 0) + 1
    return {"platforms": platforms, "sites": totals, "questions": cells}


def differences(api, mine):
    """接口结果和重数结果不一样的地方，一处一句话。"""
    out = []

    def check(what, theirs, ours):
        if theirs != ours:
            out.append(f"{what}：接口是 {theirs}，重数是 {ours}")

    for p in api["platforms"]:
        check(p["label"], {k: p[k] for k in ("round", "asked", "known")}, mine["platforms"].get(p["platform"]))
    check("平台", sorted(p["platform"] for p in api["platforms"]), sorted(mine["platforms"]))
    check("网站汇总", {s["site"]: s["times"] for s in api["sites"] if s["times"]}, mine["sites"])
    check("问题", sorted(q["question_id"] for q in api["questions"]), sorted(mine["questions"]))
    for q in api["questions"]:
        for platform, c in q["platforms"].items():
            ours = mine["questions"].get(q["question_id"], {}).get(platform, {"asked": 0, "known": 0, "mentioned": 0, "sites": {}, "pages": {}})
            what = f"{q['text'] or q['question_id']}（{platform}）"
            check(what, {k: c[k] for k in ("asked", "known", "mentioned")}, {k: ours[k] for k in ("asked", "known", "mentioned")})
            check(f"{what}的网站", {s["site"]: s["times"] for s in c["sites"]}, ours["sites"])
            pages = [((s["site"], (split_url(p["url"]) or ("", "", p["url"]))[2]), p["times"]) for s in c["sites"] for p in s["pages"]]
            check(f"{what}的网页", dict(pages), ours["pages"])
            check(f"{what}有没有重复列网页", len(pages), len(ours["pages"]))
            for s in c["sites"]:
                times = [p["times"] for p in s["pages"]]
                check(f"{what}里 {s['site']} 的网页顺序", times, sorted(times, reverse=True))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="独立重数每家 AI 引用过的网站和网页")
    ap.add_argument("product", help="产品编号 product_id")
    ap.add_argument("api", nargs="?", help="GET /api/where 的返回，存成的文件")
    ap.add_argument("--version", default="formal", help="题库版本")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(ROOT / "src"))
    from geo.db import get_db
    mine = recount(get_db(), a.product, a.version)
    for platform, p in mine["platforms"].items():
        print(f"{platform}：第 {p['round']} 轮，{p['asked']} 条回答，{p['known']} 条有来源信息" if p["round"] else f"{platform}：没有采完的一轮")
    if not a.api:
        for platform in CHANNEL:  # 各平台分开列：通义是搜到的网页，别的是引用的网页，不能加在一起排
            print(f"{platform}{'搜到' if platform == 'qwen_api' else '引用'}过的网站：")
            for n, site in sorted((-times[platform], site) for site, times in mine["sites"].items() if platform in times):
                print(f"  {site}：{-n}")
        return 0
    with open(a.api, encoding="utf-8") as f:
        wrong = differences(json.load(f), mine)
    print("\n".join(wrong) or "逐项一致")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
