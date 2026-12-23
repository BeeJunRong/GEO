#!/usr/bin/env python3
"""考试：让现行打分程序做一份题，出分数，并检查能不能上线。说明见 docs/26。

用法：
    python tools/run_exam.py --set hard --llm off --baseline tests/data/gold_hard_baseline.json   # CI 跑的就是这条
    python tools/run_exam.py --set hard --save
    python tools/run_exam.py --set practice --product 产品编号 --save
    python tools/run_exam.py --set sealed --product 产品编号 --save

不许上线时退出码是 1。封存份只打印、只保存总分。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geo.config import get_settings  # noqa: E402
from geo.db import col  # noqa: E402
from geo.evalset.agreement import unsteady  # noqa: E402
from geo.evalset.gate import GateResult, check_release, right_ones  # noqa: E402
from geo.evalset.metrics import POINTS, not_measured, pair_spans  # noqa: E402
from geo.evalset.runner import run_exam  # noqa: E402
from geo.evalset.store import load_set  # noqa: E402
from geo.evalset.system import answer_item, rule_only  # noqa: E402
from geo.llm.client import llm_conf  # noqa: E402
from geo.scoring.claims import claim_llm_on  # noqa: E402
from geo.scoring.engine import RULE_VERSION  # noqa: E402
from geo.scoring.extract_steps import claim_mode  # noqa: E402
from geo.utils.soft_delete import live  # noqa: E402

DATA = ROOT / "tests" / "data"
HARD_ITEMS, HARD_FACTS, HARD_BASELINE = (DATA / f"gold_hard{x}" for x in (".jsonl", "_facts.json", "_baseline.json"))
SET_NAMES = {"hard": "难题", "practice": "练习份", "sealed": "封存份"}
VERDICTS = {"supported": "支持", "contradicted": "矛盾", "unverified": "查不到"}


def load_hard() -> tuple[list[dict], dict[str, dict], dict[str, list[dict]]]:
    """(题目, {题号: 标准答案}, {事实库版本: 事实})"""
    lines = HARD_ITEMS.read_text(encoding="utf-8").splitlines()
    items = [json.loads(line) for line in lines if line.strip()]
    golds = {i["item_id"]: i.pop("gold") for i in items}
    # 难题都没写日期，有效期按事实版本的日期算；不带上就会按运行当天算，过了年成绩会变
    facts = {v["version_id"]: [{**f, "as_of": v["created_at"]} for f in v["facts"]]
             for v in json.loads(HARD_FACTS.read_text(encoding="utf-8"))}
    return items, golds, facts


def exam(set_name: str, items: list[dict], golds: dict[str, dict], facts: dict[str, list[dict]], *, llm: bool,
         label_source: dict[str, Any], product_id: str | None = None, workers: int = 1) -> dict[str, Any]:
    if llm:
        system = answer_item
    else:  # 说法带了类别的题（难题）可以不靠模型，只考判定
        system = rule_only({i: g["facts"] for i, g in golds.items()
                            if g["facts"] is not None and all("category" in f for f in g["facts"])})
    return run_exam(items, golds, facts, system, {
        "set": set_name, "product_id": product_id, "llm": "on" if llm else "off", "model": llm_conf()[1] if llm else None,
        "claim_mode": claim_mode() if llm else None,
        "claim_llm": ("on" if claim_llm_on(llm_conf()[0]) else "off") if llm else None,
        "code_version": _code_version(), "rule_version": RULE_VERSION, "label_source": label_source},
        workers=workers)


def _code_version() -> str:
    if version := get_settings().version:  # 部署后的镜像里没有 git，用发版时写入的版本
        return version
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "未知"


def last_release(run: dict[str, Any]) -> dict[str, Any] | None:
    """同一种题、同样的抽取方式和模型开关，上一次放行的成绩。提前结束的不算：大多数题没有考，拿它当底什么都比得过。"""
    same = {k: run[k] for k in ("set", "llm", "product_id", "claim_mode", "claim_llm")}
    return col("gold_runs").find_one(live({**same, "gate.ok": True, "skipped": {"$in": [0, None]}}), sort=[("at", -1)])


def write_baseline(run: dict[str, Any], path: Path) -> None:
    head = {"note": "这是当前规则做难题的底账，用来发现退步，不是合格线，也不是都答对了："
                    "right 对，wrong 错，unavailable 没有测到；claims 是每条说法判得对不对，1 对 0 不对。用 tools/run_exam.py --write-baseline 更新，不要手改。",
            **{k: run[k] for k in ("set", "llm", "claim_mode", "claim_llm", "rule_version", "n_items", "items_sha256")},
            "summary": {**{p: m["items"] for p, m in run["points"].items()},
                        "time_sensitive": run["time_sensitive"]["items"]}}
    lines = [f'  {json.dumps(i)}: {json.dumps({p: s for p, s in st.items() if s})}' for i, st in run["status"].items()]
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2] + ',\n "status": {\n' + ",\n".join(lines) + "\n }\n}\n"
    path.write_text(text, encoding="utf-8", newline="\n")


# ---- 打印 ----

def _score(m: dict[str, Any]) -> str:
    if not m["n"]:
        return "没有要考的"
    ci = f"，范围 {m['ci'][0]:.0%}–{m['ci'][1]:.0%}" if m["ci"] else "，只有一个问题，算不出范围"
    return f"{m['value']:.1%}（{m['k']}/{m['n']}）{ci}"


def _show_labels(source: dict[str, Any]) -> None:
    """答案是谁标的、有多一致。"""
    people, models = (f"（{source[k]} {unit}标）" if source.get(k) else "" for k, unit in (("people", "个人"), ("models", "个模型")))
    print(f"标准答案：人工 {source['human']} 条{people}，AI {source['ai']} 条{models}。"
          + (f"AI 的这些里，有 {source['half']} 条的提及、推荐、位次是人标的。" if source.get("half") else "")
          + ("AI 的答案还没有人核对，这次的分数只能叫「和 AI 答案的一致率」。" if source["ai"] else "")
          + ("" if "agreement" in source else "没有记录一致率。"))
    for kind, name, used in (("human", "人工", people), ("ai", "AI ", models)):
        rows = [r for r in source.get("agreement", []) if r["a"]["type"] == kind]
        if used and not rows:
            print(f"{name}标注还没有做过一致性检查。")
        for r in rows:
            who = f"{r['a']['name']} 前后两次" if r["kind"] == "repeat" else f"{r['a']['name']} 和 {r['b']['name']}"
            print(f"一致率：{who}，比了 {r['n']} 题，" + "、".join(
                f"{label} {r[p]['rate']:.0%}（{r[p]['agree']}/{r[p]['n']}）" for p, label in POINTS.items() if r[p]["n"]))


def show(run: dict[str, Any], previous: dict[str, Any] | None) -> None:
    model = f"模型 {run['model']}，说法抽取方式 {run['claim_mode']}" if run["model"] else "没有用模型"
    if run["claim_llm"] == "off":
        model += "，文字类说法没有交给模型对照"
    print(f"{SET_NAMES[run['set']]} {run['n_items']} 条，来自 {run['n_groups']} 个问题；规则 {run['rule_version']}，"
          f"代码 {run['code_version']}，{model}")
    if not run["n_items"]:
        print("还没有标好答案的题，没有成绩。")
        return
    _show_labels(run["label_source"])
    if run["set"] != "hard":
        print("真实回答里矛盾很少，矛盾判得准不准主要看难题。")
    if run["errors"]:
        print(f"有 {run['errors']} 条作答时出错，按没有测到算。")
    if run.get("skipped"):
        print(f"模型服务没有回应，考试提前结束，还有 {run['skipped']} 题没有考，按没有测到算。")
    print()
    for p, name in {**POINTS, "time_sensitive": "会过期的说法（单独算）"}.items():
        m = run["points"].get(p) or run[p]
        n = m["items"]
        if not_measured(p, m, run["llm"]):
            why = "这一项要用模型" if run["llm"] == "off" else f"{n['unavailable']} 题"
            print(f"{name}：没有测到（{why}）")
            continue
        old = ((previous or {}).get("points") or {}).get(p) or {}
        was = f"，上次 {old['value']:.1%}" if old.get("value") is not None else ""
        print(f"{name}：{_score(m)}{was}；按题算，对 {n['right']}、错 {n['wrong']}、没有测到 {n['unavailable']}")
        if p == "mention":
            print(f"    没提到却说提到了（多报 {m['false_positive']} 条），提到了没认出来（漏报 {m['false_negative']} 条）")
        if p in ("recommend", "fact_extract"):
            print(f"    说有的里面确实有：{_score(m['precision'])}")
            print(f"    该找的找到多少：{_score(m['recall'])}")
        if p == "fact_verdict":
            print(f"    判为矛盾的确实矛盾：{_score(m['contradicted']['precision'])}")
            print(f"    真矛盾找出来多少：{_score(m['contradicted']['recall'])}")
            print(f"    错误类型填对：{_score(m['error_type'])}")
    if run.get("status"):
        _show_mistakes(run)


def _show_mistakes(run: dict[str, Any]) -> None:
    """难题按题型列，真实回答没有题型，按考点列。都是错得多的在前。"""
    groups: dict[str, list[str]] = {}
    for item_id, st in run["status"].items():
        wrong = [POINTS.get(p, "会过期的说法") for p, s in st.items() if s == "wrong"]
        if wrong and run["set"] == "hard":
            groups.setdefault(run["answers"][item_id]["case_type"], []).append(f"{item_id}（{'、'.join(wrong)}）")
        elif wrong:
            for name in wrong:
                groups.setdefault(name, []).append(item_id)
    print("\n答错的题：" if groups else "\n没有答错的题。")
    for name, rows in sorted(groups.items(), key=lambda x: -len(x[1])):
        print(f"  {name} {len(rows)} 题：{'，'.join(rows)}")
        if name == POINTS["fact_verdict"]:
            for change, ids in sorted(_wrong_verdicts(run, rows).items(), key=lambda x: -len(x[1])):
                print(f"    {change} {len(ids)} 条：{'，'.join(dict.fromkeys(ids))}")


def _wrong_verdicts(run: dict[str, Any], item_ids: list[str]) -> dict[str, list[str]]:
    """事实判定错在哪：{"标准答案→系统答案": [每条说法所在的题号]}。会过期的、AI 说不拢的不算。"""
    out: dict[str, list[str]] = {}
    for item_id in item_ids:
        gold, system = (run["answers"][item_id][k]["facts"] for k in ("gold", "output"))
        pairs = pair_spans(gold, system)
        for i, ok in enumerate(run["status"][item_id]["claims"]):
            if ok == "0" and not gold[i]["time_sensitive"]:
                got = VERDICTS[system[pairs[i]]["verdict"]] if i in pairs else "没抽到"
                out.setdefault(f"{VERDICTS[gold[i]['verdict']]}→{got}", []).append(item_id)
    return out


def show_gate(run: dict[str, Any], previous: dict[str, Any] | None, gate: GateResult) -> None:
    print()
    if run["set"] == "practice" and gate.ok:
        print("练习份只用来找错题，不决定能不能上线。")
        return
    how = "" if previous else "（没有上次的成绩可比）"
    print(f"上线检查：{'通过' + how if gate.ok else '不许上线'}")
    if previous and previous.get("model") and previous["model"] != run["model"]:
        print(f"上次用的模型是 {previous['model']}。换了模型，对错会来回变，不一定是规则变差了。")
    for r in gate.reasons:
        print(f"  - {r}")
    if previous and run.get("status"):
        better = sum(len(set(right_ones(st)) - set(right_ones(previous["status"].get(i, {}))))
                     for i, st in run["status"].items())
        if better:
            print(f"比上次多答对 {better} 处。如果比的是基线文件，请用 --write-baseline 更新，不然以后退步了看不出来。")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="考试并检查能不能上线")
    ap.add_argument("--set", dest="set_name", choices=SET_NAMES, required=True, help="hard 难题，practice 练习份，sealed 封存份")
    ap.add_argument("--product", help="产品编号，考练习份和封存份时必填")
    ap.add_argument("--llm", choices=("on", "off"), default="on", help="off：不用模型，只考规则能做的部分")
    ap.add_argument("--baseline", type=Path, help="和这份基线文件比；不填就和数据库里上次放行的成绩比")
    ap.add_argument("--write-baseline", type=Path, help="把这次难题的对错存成基线文件")
    ap.add_argument("--save", action="store_true", help="成绩存进数据库，成绩页能看到")
    ap.add_argument("--workers", type=int, default=1, help="同时考几题，默认 1。先确认模型服务能同时处理这么多，不然会超时")
    ap.add_argument("--override", help="变差了仍要放行，或标注前后不一致仍要考时写理由，会和成绩一起保存")
    a = ap.parse_args(argv)
    hard, llm = a.set_name == "hard", a.llm == "on"
    if not hard and not a.product:
        ap.error("考练习份和封存份要用 --product 指定产品")
    if a.workers < 1:
        ap.error("--workers 至少是 1")
    if not hard and a.write_baseline:
        ap.error("基线文件要放进公开仓库，只能存难题的。练习份和封存份用 --save 存进数据库")
    if llm and not llm_conf()[0]:
        sys.exit("没有配置模型地址。先在设置页或 .env 的 LLM_BASE_URL 里填好，或者加 --llm off 只考规则能做的部分")

    if hard:
        items, golds, facts = load_hard()
        by_ai = sum(i["labeled_by"] == "ai" for i in items)
        source = {"human": len(items) - by_ai, "ai": by_ai}
    else:
        items, golds, source = load_set(a.product, a.set_name)
        if (bad := unsteady(source["agreement"])) and not (a.override or "").strip():
            sys.exit("\n".join([*bad, "先改好标注规则、按新规则重标，再来考。确实要现在考，加上 --override 写明理由，理由会和成绩一起保存。"]))
        versions = {i["facts_version"] for i in items if i.get("facts_version")}
        facts = {v["version_id"]: v["facts"] for v in col("fact_versions").find(live({"version_id": {"$in": sorted(versions)}}))}
    run = exam(a.set_name, items, golds, facts, llm=llm, label_source=source, product_id=None if hard else a.product,
               workers=a.workers)

    if a.baseline:
        previous = json.loads(a.baseline.read_text(encoding="utf-8"))
    else:  # 难题不存成绩时不碰数据库，没有数据库的机器也能跑
        previous = last_release(run) if a.save or not hard else None
    gate = check_release(run, previous, a.override)
    show(run, previous)
    show_gate(run, previous, gate)
    if a.write_baseline:
        write_baseline(run, a.write_baseline)
        print(f"基线已存到 {a.write_baseline}")
    if a.save:
        col("gold_runs").insert_one({**run, "gate": {"ok": gate.ok, "reasons": gate.reasons}})
        print(f"成绩已保存，编号 {run['run_id']}")
    return 0 if gate.ok else 1


if __name__ == "__main__":
    sys.exit(main())
