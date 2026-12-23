"""评测集的存取：题目、标注记录、轮到谁标哪一题、成绩。

标注记录只增不改。盲标靠 next_item 只交出题目本身，由接口层挑字段；
看过详情（别人的答案）的题记在 opened_by 里，不再让这个人盲标。
"""
from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from typing import Any

from pymongo.errors import DuplicateKeyError

from ..db import col
from ..facts.store import usable_facts
from ..facts.versions import content
from ..utils.soft_delete import audit, live, now
from .agreement import POINTS, agreed, agreement, same_answer
from .ai_labeler import GUIDELINE
from .metrics import not_measured

REPEAT_N, REPEAT_AFTER = 20, timedelta(days=7)

RECOMMEND = ("recommend", "mentioned_only", "negative")
VERDICTS = ("supported", "contradicted", "unverified")
ERROR_TYPES = ("factual", "outdated", "confusion", "overclaim", "bad_comparison", "fabricated")


class LabelError(ValueError):
    """标注内容不合要求。文字直接给标注的人看。"""


class NotYourTurn(ValueError):
    """这题现在不用这个人标。"""


# ---------- 题目 ----------

def save_items(items: list[dict[str, Any]]) -> int:
    """存题目，已有的不动。返回新增条数。"""
    have = {d["item_id"] for d in col("gold_items").find(
        live({"item_id": {"$in": [i["item_id"] for i in items]}}), {"item_id": 1})}
    new = [dict(i) for i in items if i["item_id"] not in have]
    if new:
        col("gold_items").insert_many(new)
    return len(new)


def to_label(product_id: str) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """AI 标注要用的题目和事实。看过答案的记录不带出去。"""
    items = [{k: v for k, v in i.items() if k != "opened_by"} for i in _items(product_id)]
    return items, {v: list(facts.values()) for v, facts in _versions(product_id).items()}


def use_version(product_id: str, version_id: str) -> int:
    """标注和考试改用这一版事实库。"""
    return col("gold_items").update_many(live({"product_id": product_id}),
                                         {"$set": {"facts_version": version_id}}).matched_count


def _items(product_id: str, **query: Any) -> list[dict[str, Any]]:
    return list(col("gold_items").find(live({"product_id": product_id, **query}), {"_id": 0}).sort("item_id", 1))


def _versions(product_id: str) -> dict[str, dict[str, dict]]:
    """{版本: {fact_id: 事实}}"""
    return {v["version_id"]: {f["fact_id"]: f for f in v["facts"]}
            for v in col("fact_versions").find(live({"product_id": product_id}))}


# ---------- 标注记录 ----------

def check_answer(answer: dict[str, Any], text: str, fact_ids: set[str] | None) -> dict[str, Any]:
    """校验一份答案，只留 K2 的字段。fact_ids 为 None 表示事实库还没有固定版本，说法先不标。"""
    mentioned, recommend, rank = answer.get("mentioned"), answer.get("recommend"), answer.get("rank")
    facts = answer.get("facts")
    if not isinstance(mentioned, bool):
        raise LabelError("请先选有没有提到品牌")
    if not mentioned:
        if recommend or rank or facts:
            raise LabelError("没提到品牌时，不用填推荐、位次和说法")
        return {"mentioned": False, "recommend": None, "rank": None, "facts": []}
    if recommend not in RECOMMEND:
        raise LabelError("请选推荐情况")
    if rank is not None and (type(rank) is not int or rank < 1):
        raise LabelError("第几个出现，要填 1 以上的整数；只提到一个品牌时不填")
    if fact_ids is None:
        if facts:
            raise LabelError("事实库还没有固定版本，先不用标说法")
        return {"mentioned": True, "recommend": recommend, "rank": rank, "facts": None}
    if not isinstance(facts, list):
        raise LabelError("缺少说法")
    return {"mentioned": True, "recommend": recommend, "rank": rank,
            "facts": [_check_claim(f, i, text, fact_ids) for i, f in enumerate(facts, 1)]}


def _check_claim(f: Any, no: int, text: str, fact_ids: set[str]) -> dict[str, Any]:
    if not isinstance(f, dict):
        raise LabelError(f"第 {no} 条说法格式不对")
    span, start, end, verdict = f.get("span"), f.get("start"), f.get("end"), f.get("verdict")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text) or text[start:end] != span:
        raise LabelError(f"第 {no} 条说法和回答原文对不上，请删掉重新选一次")
    if verdict not in VERDICTS:
        raise LabelError(f"第 {no} 条说法还没选支持、矛盾或查不到")
    judged = verdict != "unverified"
    if judged and str(f.get("fact_id")) not in fact_ids:
        raise LabelError(f"第 {no} 条说法要选一条事实作依据；找不到依据就选查不到")
    wrong = verdict == "contradicted"
    if wrong and f.get("error_type") not in ERROR_TYPES:
        raise LabelError(f"第 {no} 条说法要选错在哪里")
    return {"span": span, "start": start, "end": end, "verdict": verdict,
            "error_type": f["error_type"] if wrong else None, "fact_id": f["fact_id"] if judged else None,
            "time_sensitive": bool(f.get("time_sensitive"))}


def _next_seq(item_id: str, labeler: dict[str, str]) -> int:
    return col("gold_labels").count_documents(
        {"item_id": item_id, "labeler.type": labeler["type"], "labeler.name": labeler["name"]}) + 1


def add_label(item: dict[str, Any], labeler: dict[str, str], answer: dict[str, Any] | None = None, *,
              skipped: bool = False, note: str = "", kind: str = "new", seq: int | None = None) -> dict[str, Any]:
    """记一次标注。labeler = {type: human|ai, name}。

    kind：new 盲标，repeat 隔几天重标，final 看过别人答案后再定，redo 看过答案的人因为规则或事实改了再标一次。
    """
    version = item.get("facts_version")
    if skipped:
        answer = None
    else:
        fact_ids = set(_versions(item["product_id"])[version]) if version else None
        answer = check_answer(answer or {}, item["answer"], fact_ids)
    seq = seq or _next_seq(item["item_id"], labeler)
    doc = {"label_id": f"gl-{uuid.uuid4().hex[:10]}", "item_id": item["item_id"], "product_id": item["product_id"],
           "labeler": {"type": labeler["type"], "name": labeler["name"]}, "guideline": GUIDELINE,
           "facts_version": version, "kind": kind, "seq": seq, "at": now(),
           "answer": answer, "skipped": skipped, "note": note.strip()[:500]}
    try:  # 同一个人同一题的同一次只能存进一条
        col("gold_labels").insert_one({"_id": f"{item['item_id']}/{labeler['type']}/{labeler['name']}/{seq}", **doc})
    except DuplicateKeyError as exc:
        raise NotYourTurn("这题刚才已经存过了") from exc
    return doc


def save_ai_labels(product_id: str, rows: list[dict[str, Any]]) -> int:
    """存 AI 标注，一题两个模型各一条。rows: [{"item_id", "facts_version", "answers": {模型名: K2}}]。

    先全部检查再存；标的时候用的事实库和题目现在用的不是同一版，也不能存。
    """
    items, versions = {i["item_id"]: i for i in _items(product_id)}, _versions(product_id)
    for r in rows:
        item = items.get(r["item_id"])
        if not item or r["facts_version"] != item.get("facts_version"):
            raise LabelError(f"{r['item_id']}：没有这道题，或者标完以后换了事实库版本，请重新导出再标")
        ids = set(versions[item["facts_version"]]) if item.get("facts_version") else None
        for answer in r["answers"].values():
            check_answer(answer, item["answer"], ids)
    for r in rows:
        for model, answer in r["answers"].items():
            add_label(items[r["item_id"]], {"type": "ai", "name": model}, answer)
    return len(rows)


def _labels(product_id: str) -> dict[str, list[dict[str, Any]]]:
    """{题号: [标注记录，旧的在前]}"""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in col("gold_labels").find(live({"product_id": product_id})).sort([("at", 1), ("seq", 1)]):
        out[x["item_id"]].append(x)
    return out


# ---------- 以谁为准 ----------

def _latest(labels: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """人工或 AI 每个标注者最近一次的答案，新的在后。跳过的、按旧规则标的不算。"""
    done = [x for x in labels if x["labeler"]["type"] == kind and not x["skipped"] and x["guideline"] == GUIDELINE]
    by_name = {x["labeler"]["name"]: x for x in sorted(done, key=lambda x: x["at"])}
    return sorted(by_name.values(), key=lambda x: x["at"])


def _by_people(labels: list[dict[str, Any]], complete: bool) -> list[dict[str, Any]]:
    """说法也标了的才算标完（complete）。商量后定的排最后，后来的盲标盖不掉它。"""
    done = [x for x in _latest(labels, "human") if (x["answer"]["facts"] is not None) == complete]
    return sorted(done, key=lambda x: x["kind"] == "final")


def _people_differ(labels: list[dict[str, Any]]) -> bool:
    """几个人标的不一样，又还没商量出结果。"""
    people = _latest(labels, "human")
    return not any(x["kind"] == "final" for x in people) and any(
        not same_answer(x["answer"], y["answer"]) for x, y in combinations(people, 2))


def needs_human(labels: list[dict[str, Any]]) -> bool:
    """两个 AI 的答案不一致，又还没有人标完。"""
    return not _by_people(labels, complete=True) and any(
        not same_answer(x["answer"], y["answer"]) for x, y in combinations(_latest(labels, "ai"), 2))


def pick(labels: list[dict[str, Any]]) -> dict[str, Any] | None:
    """这题以哪条标注为准：人工优先，取最新；没有人工时，用两个 AI 一致的部分。

    人只标了提及、推荐、位次的，这三项用人的，说法用 AI 的；AI 也给不出时说法为空值，考试不考说法。
    """
    if done := _by_people(labels, complete=True):
        return done[-1]
    by_ai = _by_ai(labels)
    if not (half := _by_people(labels, complete=False)):
        return by_ai
    if not by_ai or not by_ai["answer"]["mentioned"]:
        return half[-1]
    return {**by_ai, "answer": {**half[-1]["answer"], "facts": by_ai["answer"]["facts"]}, "half": half[-1]}


def _by_ai(labels: list[dict[str, Any]]) -> dict[str, Any] | None:
    done = _latest(labels, "ai")[-2:]
    # 有一个还没标说法，或两个对着不同版本的事实标，都没法合
    if not done or any(x["answer"]["facts"] is None or x["facts_version"] != done[-1]["facts_version"] for x in done):
        return None
    answer = agreed(done[0]["answer"], done[-1]["answer"])
    return {**done[-1], "answer": answer} if answer else None


def resolve(labels: list[dict[str, Any]]) -> dict[str, Any] | None:
    chosen = pick(labels)
    return chosen["answer"] if chosen else None


def load_set(product_id: str, split: str) -> tuple[list[dict], dict[str, dict], dict[str, Any]]:
    """考试用的一份题：(题目, {题号: 答案}, 答案是谁标的)。

    没标的，和答案引用的事实在题目用的这一版里已经改掉的，都不算在内；前三项是人标的，只去掉说法。
    答案是谁标的：human、ai 各几题，half 是 AI 的题里前三项由人标的，people、models 是几个人、几个模型，agreement 是一致率。
    """
    labels, versions = _labels(product_id), _versions(product_id)
    items, golds, count, who = [], {}, {"human": 0, "ai": 0, "half": 0}, {"human": set(), "ai": set()}
    for i in _items(product_id, split=split):
        mine = labels[i["item_id"]]
        x = pick(mine)
        if x and _cites_changed(x, versions, versions.get(i.get("facts_version")) or {}):
            x = x.get("half")
        if not x:
            continue
        items.append({k: v for k, v in i.items() if k != "opened_by"})
        golds[i["item_id"]] = x["answer"]
        kind, half = x["labeler"]["type"], "half" in x
        count[kind] += 1
        count["half"] += half
        if kind == "ai":
            who["ai"] |= {y["labeler"]["name"] for y in _latest(mine, "ai")[-2:]}
        if kind == "human" or half:
            who["human"] |= {y["labeler"]["name"] for y in _latest(mine, "human")}
    return items, golds, {
        **count, "people": len(who["human"]), "models": len(who["ai"]),
        "agreement": [r for r in consistency(product_id) if r["a"]["type"] == r["b"]["type"]
                      and {r["a"]["name"], r["b"]["name"]} <= who[r["a"]["type"]]]}


# ---------- 哪些要重看 ----------

def _cites_changed(label: dict[str, Any], versions: dict[str, dict], current: dict[str, dict]) -> bool:
    """标注引用的事实，和标的时候比有没有变（包括被删掉）。"""
    then = versions.get(label["facts_version"]) or {}
    cited = {f["fact_id"] for f in label["answer"]["facts"] or [] if f["fact_id"]}
    return any(content(then.get(fid)) != content(current.get(fid)) for fid in cited)


def outdated_items(product_id: str) -> list[str]:
    """答案引用的事实现在已经改了、删了或裁决后不用了的题。"""
    versions = _versions(product_id)
    current = {f["fact_id"]: f for f in usable_facts(product_id, expired=True)}
    known = {i["item_id"] for i in _items(product_id)}
    return sorted(i for i, labels in _labels(product_id).items()
                  if i in known and (x := pick(labels)) and _cites_changed(x, versions, current))


def _redo_reason(label: dict[str, Any], item: dict[str, Any], versions: dict[str, dict]) -> str | None:
    """我上次标的还算不算数。和题目现在用的版本比，不和刚改的事实比：没存新版本前重标也没用。"""
    if label["guideline"] != GUIDELINE:
        return "guideline_changed"
    version = item.get("facts_version")
    if label["answer"]["facts"] is None:
        return "facts_ready" if version else None
    return "facts_changed" if _cites_changed(label, versions, versions.get(version) or {}) else None


# ---------- 轮到谁标哪一题 ----------

def _utc(at: datetime) -> datetime:
    return at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at


def _board(product_id: str, name: str) -> dict[str, Any]:
    """这个人的标注进度：todo 要标的、repeat 可以重标的、mine 标过的（包括要重标的）、may_open 可以看详情的。"""
    versions, labels = _versions(product_id), _labels(product_id)
    todo, later, done, own, may_open, waiting, repeated = [], [], {}, set(), set(), [], 0
    for item in _items(product_id):
        mine = [x for x in labels[item["item_id"]] if x["labeler"] == {"type": "human", "name": name}]
        finished = [x for x in mine if not x["skipped"]]
        why = _redo_reason(finished[-1], item, versions) if finished else None
        opened = name in item.get("opened_by", [])
        again = any(x["kind"] == "repeat" and x["guideline"] == GUIDELINE for x in finished)
        repeated += again
        if finished:
            own.add(item["item_id"])
        # 只标了一半的、要重标的都还得再盲标一次，这之前不能看
        if opened or (finished and not why and finished[-1]["answer"]["facts"] is not None):
            may_open.add(item["item_id"])
        if finished and not why:
            done[item["item_id"]] = finished[-1]
        elif not opened or why:  # 看过详情的不再盲标，但标过的要重标时照样回来
            if mine and mine[-1]["skipped"]:
                later.append((mine[-1]["at"], item, why or "skipped"))
            else:  # 按题号排。不能把 AI 有分歧的插到前面，和题目清单一对就看得出来
                todo.append((item, why))
        if not opened and not again:
            waiting.append((mine[-1]["at"] if mine and mine[-1]["skipped"] else datetime.min, item))

    # 重标哪些题一开始就定好（按人和题号算出来的随机顺序），不会只抽到最早标的那几条
    waiting.sort(key=lambda x: hashlib.sha1(f"{name}:{x[1]['item_id']}".encode()).hexdigest())
    waiting = waiting[:max(0, REPEAT_N - repeated)]
    ready_at = {i["item_id"]: _utc(done[i["item_id"]]["at"]) + REPEAT_AFTER for _, i in waiting if i["item_id"] in done}
    ready = [x for x in waiting if ready_at.get(x[1]["item_id"], now() + REPEAT_AFTER) <= now()]
    later.sort(key=lambda x: x[0])
    ready.sort(key=lambda x: x[0])
    return {"todo": todo + [(i, why) for _, i, why in later], "skipped": len(later), "done": len(done), "mine": own,
            "may_open": may_open,
            "repeat": [(i, "repeat") for _, i in ready], "repeat_left": len(waiting), "repeat_done": repeated,
            "repeat_from": min(ready_at.values(), default=None), "labels": labels}


def next_item(product_id: str, name: str, repeat: bool = False) -> tuple[dict[str, Any], str | None] | None:
    """下一题和要标的原因；没有要标的返回 None。返回的题目带全部字段，给标注的人看之前要先挑字段。"""
    return next(iter(_board(product_id, name)["repeat" if repeat else "todo"]), None)


def save_answer(item: dict[str, Any], name: str, answer: dict[str, Any] | None, *,
                skipped: bool = False, note: str = "") -> dict[str, Any]:
    """存一个人标的结果。算第一次、重标还是商量后定的，由系统判断，不由页面说了算。"""
    who = {"type": "human", "name": name}
    seq = _next_seq(item["item_id"], who)  # 先占好次数再检查：两个请求同时来，后存的会撞号
    board = _board(item["product_id"], name)
    kind = next((k for k, key in (("new", "todo"), ("repeat", "repeat"))
                 if any(i["item_id"] == item["item_id"] for i, _ in board[key])), None)
    if name in item.get("opened_by", []):
        kind = "redo" if kind else "final"  # 要重标的先各标各的，不一样再商量
    elif not kind:
        raise NotYourTurn("这题你已经标过了")
    return add_label(item, who, answer, skipped=skipped, note=note, kind=kind, seq=seq)


def progress(product_id: str, name: str) -> dict[str, Any]:
    b = _board(product_id, name)
    chosen = [pick(x) for x in b["labels"].values()]
    return {"total": len(_items(product_id)), "todo": len(b["todo"]), "skipped": b["skipped"], "done": b["done"],
            "repeat_left": b["repeat_left"], "repeat_ready": len(b["repeat"]), "repeat_done": b["repeat_done"],
            "repeat_from": b["repeat_from"], "outdated": len(outdated_items(product_id)),
            "needs_human": sum(map(needs_human, b["labels"].values())),
            "by_human": sum(bool(x) and x["labeler"]["type"] == "human" for x in chosen),
            "by_ai": sum(bool(x) and x["labeler"]["type"] == "ai" for x in chosen)}


# ---------- 看详情 ----------

def open_item(item: dict[str, Any], actor: dict[str, Any]) -> int:
    """看过答案的题不能再用来做上线前的考试：同一个问题的封存题全部转到练习份。返回转了几条。"""
    moved = 0
    if item["split"] == "sealed":
        moved = col("gold_items").update_many(
            live({"product_id": item["product_id"], "group": item["group"], "split": "sealed"}),
            {"$set": {"split": "practice"}}).modified_count
    col("gold_items").update_one(live({"item_id": item["item_id"]}), {"$addToSet": {"opened_by": actor["username"]}})
    audit("gold_item_opened", actor=actor, target=item["item_id"], detail={"group": item["group"], "moved_to_practice": moved})
    return moved


def same_question(item: dict[str, Any]) -> int:
    """封存份里同一个问题有几道题。"""
    return len(_items(item["product_id"], group=item["group"], split="sealed"))


def may_open(item: dict[str, Any], name: str) -> bool:
    """标注员自己标完了这题，才能看别人的答案。"""
    return item["item_id"] in _board(item["product_id"], name)["may_open"]


def item_labels(item: dict[str, Any]) -> list[dict[str, Any]]:
    return _labels(item["product_id"])[item["item_id"]]


def item_list(product_id: str, name: str, admin: bool) -> list[dict[str, Any]]:
    """题目清单。别人标得怎样，标注员只在自己标完之后才看得到。"""
    b, outdated = _board(product_id, name), set(outdated_items(product_id))
    out = []
    for i in _items(product_id):
        labels, labelled = b["labels"][i["item_id"]], i["item_id"] in b["mine"]
        can_open = admin or i["item_id"] in b["may_open"]
        row = {"item_id": i["item_id"], "question": i["question"], "labelled": labelled, "can_open": can_open,
               "differs": _people_differ(labels) if can_open else None,
               "outdated": i["item_id"] in outdated if labelled or admin else None}
        if admin:
            row["needs_human"] = needs_human(labels)
        out.append(row)
    return out


# ---------- 一致性 ----------

def consistency(product_id: str) -> list[dict[str, Any]]:
    """同一个人前后两次、以及每两个标注者之间的一致率。看过别人答案后再定的、按旧规则标的不算。"""
    first: dict[tuple, dict[str, dict]] = defaultdict(dict)  # 最近一次盲标
    before: dict[tuple, dict[str, dict]] = defaultdict(dict)  # 重标之前的那一次
    again: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for item_id, labels in _labels(product_id).items():
        for x in labels:
            who = (x["labeler"]["type"], x["labeler"]["name"])
            if x["skipped"] or x["guideline"] != GUIDELINE:
                continue
            if x["kind"] == "new":
                first[who][item_id] = x
            elif x["kind"] == "repeat" and item_id in first[who]:
                before[who][item_id], again[who][item_id] = first[who][item_id], x
    rows = [{"kind": "repeat", "a": who, "b": who, **agreement([*before[who].values()], [*again[who].values()])}
            for who in sorted(again)]
    rows += [{"kind": "between", "a": x, "b": y, **agreement([*first[x].values()], [*first[y].values()])}
             for x, y in combinations(sorted(first, reverse=True), 2)]
    return [{**r, "a": dict(zip(("type", "name"), r["a"])), "b": dict(zip(("type", "name"), r["b"]))}
            for r in rows if r["n"]]


# ---------- 成绩 ----------

def list_runs(product_id: str) -> list[dict[str, Any]]:
    """每次考试一行，新的在前，带和上一次同一份题的差别。

    只挑总分字段：成绩里存有每题对错和答案，封存份的错题不能从这里漏出去。
    """
    # 难题用的是虚构品牌，不归任何产品，大家都能看
    query = live({"$or": [{"product_id": product_id}, {"product_id": None, "set": "hard"}]})
    out: list[dict[str, Any]] = []
    last: dict[tuple, dict[str, Any]] = {}
    for r in col("gold_runs").find(query).sort([("at", 1), ("_id", 1)]):
        kind = tuple(r.get(k) for k in ("set", "llm", "claim_mode", "claim_llm"))
        prev, last[kind] = last.get(kind), r
        same_paper = bool(prev) and prev.get("items_sha256") == r.get("items_sha256")
        points = {}
        for p in POINTS:
            m, before = _point(r, p), _point(prev, p)
            points[p] = m and {
                "value": m.get("value"), "k": m.get("k"), "n": m.get("n"), "ci": m.get("ci"),
                "unavailable": (m.get("items") or {}).get("unavailable"), "not_measured": "not_measured" in m,
                "contradicted": _real_contradictions(m),
                "change": round(m["value"] - before["value"], 4) if same_paper and before
                and None not in (m.get("value"), before.get("value")) else None}
        out.append({**{k: r.get(k) for k in ("run_id", "at", "set", "llm", "model", "claim_mode", "claim_llm",
                                             "code_version", "rule_version", "fact_versions", "n_items", "n_groups")},
                    "label_source": _source(r), "paper_changed": bool(prev) and not same_paper, "gate": _gate(r), "points": points})
    return out[::-1]


def _source(run: dict[str, Any]) -> dict[str, Any]:
    """答案是谁标的。一致率不带名字，每组只给最低的那个考点。"""
    source = dict(run.get("label_source") or {})
    if "agreement" in source:
        source["agreement"] = [{"type": r["a"]["type"], "kind": r["kind"], "n": r["n"], "lowest": min(
            ({"point": p, **{k: r[p][k] for k in ("rate", "agree", "n")}} for p in POINTS if r[p]["n"]),
            key=lambda x: x["rate"])} for r in source["agreement"]]
    return source


def _gate(run: dict[str, Any]) -> dict[str, Any] | None:
    """能不能上线。原因里可能有题号，只有公开的难题才给看。"""
    if not (g := run.get("gate")):
        return None
    ok, reasons = bool(g.get("ok")), g.get("reasons") or []
    return {"ok": ok, "overridden": ok and bool(reasons),
            "reasons": reasons if run.get("set") == "hard" else []}


def _point(run: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    point = ((run or {}).get("points") or {}).get(name)
    if point and not_measured(name, point, run.get("llm")):
        return {"items": point.get("items"), "not_measured": True}  # 分数是按答错算出来的 0，不能给人看
    return point


def _real_contradictions(point: dict[str, Any]) -> dict[str, Any] | None:
    """判为矛盾的里，有几条确实矛盾。"""
    m = (point.get("contradicted") or {}).get("precision")
    return m and {"k": m["k"], "n": m["n"]}
