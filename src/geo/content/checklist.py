"""品牌资料清单：一个品牌通常要备齐的资料，现在有没有。docs/31 §3.3。

有没有是按关键词在知识库里找的，会认错，所以页面上把找到的那条写出来给人看。缺的记进缺证据清单，和写稿时发现的一起导出给客户填。
"""
from __future__ import annotations

import re
from typing import Any

from ..db import col
from ..facts.store import usable
from ..utils.product_match import product_name
from ..utils.soft_delete import audit, live
from . import evidence

# 编号 -> (名称, 读者为什么要知道, 在事实里怎么认)
ITEMS: dict[str, tuple[str, str, str]] = {
    "company": ("公司全称、和品牌是什么关系", "AI 要先认得出这是谁家的牌子", r"公司|集团|有限|注册商标"),
    "models": ("在售产品的型号和名称", "回答里经常把型号说错", r"型号|系列|款式|在售"),
    "price": ("每个型号的官方价格", "买之前一定会问，也最容易被说错", r"\d\s*元|价格|售价|定价"),
    "spec": ("主要规格参数", "对比时要用", r"规格|尺寸|重量|容量|功率|吸力|续航|\d\s*(?:mm|cm|kg|g|L|ml|mAh|W|Pa)\b"),
    "material": ("材质或成分", "关系到安全和耐用", r"材质|材料|成分|面料|配方|不锈钢|塑料|陶瓷"),
    "proof": ("认证和检测报告（写明机构和编号）", "说安全、说性能都要有依据", r"认证|检测|质检|报告编号|3C|国标|GB/T"),
    "warranty": ("质保多久、怎么退换", "决定买不买时常问", r"质保|保修|退换|退货|换新|三包"),
    "service": ("售后怎么联系、多久处理", "担心买了没人管", r"售后|客服|热线|上门|维修点"),
    "channel": ("在哪里能买到正品", "AI 会推荐购买渠道，说错会引到假货", r"旗舰店|官网|京东|天猫|门店|经销|专卖"),
    "who": ("适合谁、什么情况不适合", "推荐类问题就是在问这个", r"适合|不适合|适用|不建议"),
    "differ": ("各型号之间有什么区别", "常问「该买哪一款」", r"区别|相比|升级|不同的是|多了|少了"),
    "howto": ("怎么用、怎么清洁保养", "使用类问题多，竞品往往写得更全", r"使用方法|清洗|清洁|保养|安装|更换"),
    "history": ("成立时间、专利、获奖（有出处的）", "问品牌可不可信时会用到", r"成立于|创立|专利|获奖|荣誉"),
    "sales": ("销量、好评率的出处", "没有出处就不能写", r"销量|好评率|复购|累计售出"),
}


def listing(product_id: str) -> list[dict[str, Any]]:
    """state：have 有、wait 有但还没确认、asked 已经记进清单、none 没有。"""
    facts = list(col("brand_facts").find(live({"product_id": product_id})))
    asked = {r.get("need") for r in col("pending_facts").find(live({"product_id": product_id, "status": "pending"}))}
    out = []
    for key, (need, why, pattern) in ITEMS.items():
        found = [f for f in facts if re.search(pattern, f.get("fact") or "") or f.get("evidence_key") == evidence.need_key(product_id, need)
                 or key in ("price", "spec") and f.get("fact_type") == key]
        ready = [f for f in found if usable(f)]
        waiting = [f for f in found if f.get("confirmed") is False]
        out.append({"key": key, "need": need, "why": why, "count": len(ready), "example": ready[0]["fact"] if ready else waiting[0]["fact"] if waiting else "",
                    "state": "have" if ready else "wait" if waiting else "asked" if need in asked else "none"})
    return out


def ask(product_id: str, keys: list[str], user: dict[str, Any]) -> int:
    """把没有的记进缺证据清单，返回记了几项。"""
    missing = [r for r in listing(product_id) if r["key"] in keys and r["state"] == "none"]
    for r in missing:
        evidence.add(product_id, product_name(product_id), r["need"], r["why"], source="checklist", gap={})
    audit("checklist_asked", actor=user, target=product_id, detail={"keys": [r["key"] for r in missing]})
    return len(missing)
