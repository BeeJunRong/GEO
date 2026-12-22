"""豆包 C 端采集器（Playwright）。

⚠️⚠️ 未验证（铁律 3）⚠️⚠️
- R-01 反爬/验证码行为：未实测。
- R-02 页面选择器（SELECTORS）：占位猜测，**未经真实页面确认**，须实测校正。
- R-03 平台/模型版本可得性：未实测，不可得则落库标「未验证」。
本模块为设计实现；须在实际登录环境跑通、确认选择器后，方可声称可用。
验证方法：`python scripts/run_collect.py --question q-0001 --headless false`，人工登录一次，确认能取到原始 answer。

登录口径（你已确认）：未登录 -> 暂停提示用户交互登录 -> 登录后会话入库复用。
采集路径：collect_path=c_web，scoring_eligible=true（仅 C 端进评分）。
"""
from __future__ import annotations

import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..db import col
from ..scoring.r1 import BRAND_BASELINE_WORD, dim_rank, dim_sentiment  # 采集期临时提示（r4 打分回写覆盖）
from ..utils.soft_delete import live

ENTRY_URL = "https://www.doubao.com/chat/"
PLATFORM = "doubao"

# 选择器：输入框/用户角色已据 2026-12-18 --inspect 真实 DOM dump 校正；assistant 角色待最终确认。
SELECTORS: dict[str, str] = {
    "input_box": ".ProseMirror[contenteditable='true']",    # 实测 tiptap/ProseMirror contenteditable
    "send_button": "",                                       # 实测用回车发送，无独立 send 按钮
    "answer_container": "[data-message-role='assistant']",  # user 角色已实测；assistant 待确认
    "login_avatar": "img[class*='avatar']",
}
# 助手消息角色候选（user 已实测存在；以下为最可能候选，待确认）
ASSISTANT_ROLE_SELS = [
    "[data-message-role='assistant']",
    "[data-message-role='ai']",
    "[data-message-role='bot']",
]

SCREENSHOT_DIR = Path(__file__).resolve().parents[3] / "artifacts" / "screenshots"
BROWSER_PROFILE_DIR = Path(__file__).resolve().parents[3] / "artifacts" / ".browser_profile"


def _chromium_exe() -> str | None:
    """优先用 ms-playwright 缓存中最新的 chromium（chrome-linux*/chrome）。

    本机实测：playwright 1.55 自带的 chromium-1187(Chrome140) 文本输入坏死
    （page.fill/type 有 keydown 但不产生文本）；chromium-1260 正常。GEO_CHROME 可显式覆盖。
    """
    import glob
    import re
    env = os.environ.get("GEO_CHROME")
    if env:
        return env
    base = Path.home() / ".cache" / "ms-playwright"
    cands = glob.glob(str(base / "chromium-*" / "chrome-linux*" / "chrome"))
    if not cands:
        return None
    return max(cands, key=lambda p: int(re.search(r"chromium-(\d+)", p).group(1)))


def _open_page(p: Any, headless: bool):
    """持久化 profile + 降低自动化特征。

    - 去 --enable-automation / AutomationControlled：让拖拽验证码按正常浏览器渲染（人手可拖）。
    - 持久化 user_data_dir：登录+校验会话跨运行复用，减少验证码触发。
    """
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    if not headless and not os.environ.get("DISPLAY"):
        from .assist import ensure_assist
        if not ensure_assist():
            headless = True  # 无虚拟屏可用则回退无头，避免 500
    exe = _chromium_exe()
    ctx = p.chromium.launch_persistent_context(
        user_data_dir=str(BROWSER_PROFILE_DIR),
        headless=headless,
        executable_path=exe,
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
    )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


def _save_session(page: Any) -> None:
    """登录会话/Cookie 入库复用（不存明文密码）。Cookie 应加密——M1 先存引用，加密待 M1 落地补。"""
    try:
        cookies = page.context.cookies()
        col("collect_sessions").update_one(
            {"session_ref": f"{PLATFORM}:default"},
            {"$set": {"session_ref": f"{PLATFORM}:default", "platform": PLATFORM,
                      "cookie_count": len(cookies), "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    except Exception:  # noqa: BLE001
        pass


def _looks_logged_in(page: Any) -> bool:
    """自动登录检测（多选择器兜底）。仅辅助；用户回车确认为权威信号。"""
    for sel in (SELECTORS["login_avatar"], "img[class*='user']", "[class*='avatar']"):
        try:
            if page.query_selector(sel) is not None:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def ensure_login(page: Any, interactive: bool = True, timeout_s: int = 180) -> bool:
    """检测登录态；未登录则提示用户交互登录。

    用户按回车 = 确认已登录（权威放行），不再依赖可能失配的自动检测选择器（修复循环提示）。
    """
    if _looks_logged_in(page):
        _save_session(page)
        return True
    if not interactive:
        return False
    print("[登录] 未检测到登录态。请在打开的浏览器中完成登录。")
    print("[登录] 登录完成后按回车继续（回车=你确认已登录）；输入 q 退出。")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _looks_logged_in(page):
            _save_session(page)
            return True
        try:
            user_input = input("登录完成后按回车（输入 q 退出）: ").strip().lower()
        except EOFError:
            time.sleep(2)
            continue
        if user_input == "q":
            return False
        # 用户回车确认已登录：直接放行
        _save_session(page)
        return True
    return False


def ensure_login_web(page: Any, timeout_s: int = 480) -> bool:
    """无 TTY 登录模式（Web 触发采集用）：等待输入框出现=登录+校验完成，不依赖按回车。

    等待期间 pump 远程输入队列（noVNC 键盘不可用，用户在 Web「远程输入」框打字）。
    """
    from .assist import pump
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            page.wait_for_selector(SELECTORS["input_box"], timeout=3000)
            return True
        except Exception:  # noqa: BLE001
            pump(page)
    return False


def _send_question(page: Any, text: str) -> None:
    """实测：ProseMirror 输入框 click+type，回车发送。"""
    inp = page.query_selector(SELECTORS["input_box"])
    if inp is None:
        raise RuntimeError("未找到输入框")
    inp.click()
    page.keyboard.type(text)
    page.keyboard.press("Enter")


class CollectError(RuntimeError):
    """本题没采到可用回答：记为采集失败，不落快照。"""


def _last_answer(page: Any) -> str:
    """当前页面最后一条助手消息文本；没有则空串。角色候选 ASSISTANT_ROLE_SELS。"""
    for sel in ASSISTANT_ROLE_SELS:
        els = page.query_selector_all(sel)
        if els:
            return els[-1].inner_text() or ""
    return ""


def _extract_answer(page: Any, timeout_s: int = 120, captcha_wait_s: int = 60) -> str:
    """等待助手答案流式稳定后提取最后一条。

    验证码可能在发送后几秒才弹出，所以等待期间持续检测。
    验证码未过、没有回答、超时仍在输出，都抛 CollectError，由调用方记失败。
    """
    last, stable = "", False
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _captcha_present(page):
            if not _wait_captcha(page, captcha_wait_s):
                raise CollectError("captcha_unresolved_skipped")
            deadline = time.time() + timeout_s  # 人工处理完，重新计时等回答
        cur = _last_answer(page)
        stable = bool(cur.strip()) and cur == last
        if stable and len(cur) > 20:
            return cur
        last = cur
        time.sleep(2)
    if stable:
        return last  # 很短但已稳定的回答
    raise CollectError("answer_incomplete_timeout" if last.strip() else "no_answer_timeout")


def _human_pause(lo: float = 4.0, hi: float = 9.0) -> None:
    """人类拟真题间间隔：随机 lo–hi 秒抖动（固定节奏反而易被识别）。次要反机器人手段。"""
    time.sleep(random.uniform(lo, hi))


def _reset_conversation(page: Any) -> None:
    """每题新建会话：回到聊天首页，避免上一题上下文污染（用户要求）。"""
    page.goto(ENTRY_URL, wait_until="domcontentloaded")
    try:
        page.wait_for_selector(SELECTORS["input_box"], timeout=30000)
    except Exception:  # noqa: BLE001
        pass


def _expand_reference_modules(page: Any) -> int:
    """点击可能折叠的引用/工具/来源模块（豆包把引用放在工具调用模块，默认折叠）。"""
    pats = ["参考", "来源", "引用", "搜索", "工具", "深度搜索", "联网"]
    clicked = 0
    for el in page.query_selector_all("div,button,span,summary"):
        try:
            txt = (el.inner_text() or "").strip()
        except Exception:  # noqa: BLE001
            continue
        if not txt or len(txt) > 30:
            continue
        if any(p in txt for p in pats):
            try:
                el.click()
                clicked += 1
            except Exception:  # noqa: BLE001
                pass
            if clicked >= 3:
                break
    if clicked:
        time.sleep(1.5)
    return clicked


def _extract_cited(page: Any) -> list[str]:
    """从助手消息及来源面板提取引用 URL（R-15）。无引用返回空列表。

    说明：q-0001 实测答案无来源（DOM 中 0 个外部链接），cited=0 属正确；
    本函数在豆包返回带来源的答案时抓取内联/面板链接。待一个带引用答案验证。
    """
    _expand_reference_modules(page)
    urls: list[str] = []
    for sel in ASSISTANT_ROLE_SELS:
        els = page.query_selector_all(sel)
        if els:
            for a in els[-1].query_selector_all("a[href]"):
                href = a.get_attribute("href") or ""
                if href.startswith("http"):
                    urls.append(href)
            break
    # 兜底：常见来源/参考面板
    for sel in ("[class*='reference'] a[href]", "[class*='source'] a[href]", "[class*='resource'] a[href]"):
        try:
            for a in page.query_selector_all(sel):
                href = a.get_attribute("href") or ""
                if href.startswith("http") and href not in urls:
                    urls.append(href)
        except Exception:  # noqa: BLE001
            pass
    seen: list[str] = []
    for u in urls:
        if u not in seen:
            seen.append(u)
    return seen


def _brand_words(product_id: str) -> list[str]:
    """目标品牌写法集合（B3 产品即品牌）：产品名+match.names/aliases；无产品退 BRAND_BASELINE_WORD。"""
    prod = col("products").find_one({"product_id": product_id})
    if not prod or not prod.get("name"):
        return [BRAND_BASELINE_WORD]
    match = prod.get("match") or {}
    words = [str(prod["name"])] + [str(w) for w in (match.get("names") or []) + (match.get("aliases") or []) if w]
    seen: list[str] = []
    for w in words:
        if w and w not in seen:
            seen.append(w)
    return seen or [BRAND_BASELINE_WORD]


def collect_one(question_text: str, question_id: str, question_set_version: str,
                collect_round: int = 1, headless: bool = False,
                interactive_login: bool = True,
                product_id: str = "p-huawei-phone") -> dict[str, Any]:
    """采集单条问句的豆包答案，落库 eval_snapshots。幂等键 (question_id, platform, collect_round)。"""
    from playwright.sync_api import sync_playwright

    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx, page = _open_page(p, headless)
        page.goto(ENTRY_URL, wait_until="domcontentloaded")

        if not ensure_login(page, interactive=interactive_login):
            ctx.close()
            raise RuntimeError("未登录，采集中止（需交互登录）")

        # 图片校验（反机器人，R-01 实测存在）预留时间：等待输入框就绪
        print("[采集] 等待输入框就绪；若出现图片校验请在此完成（最长 120s）。")
        try:
            page.wait_for_selector(SELECTORS["input_box"], timeout=120000)
        except Exception:  # noqa: BLE001
            ctx.close()
            raise RuntimeError("输入框未就绪（图片校验未完成或页面异常）")

        _send_question(page, question_text)
        raw_answer = _extract_answer(page)
        cited_urls = _extract_cited(page)

        shot_path = SCREENSHOT_DIR / f"{question_id}_{PLATFORM}_{collect_round}_{int(time.time())}.png"
        try:
            page.screenshot(path=str(shot_path))
        except Exception:  # noqa: BLE001
            shot_path = None  # type: ignore[assignment]
        ctx.close()

    # 采集元数据（规则判定，与打分引擎一致；产品 match 优先，硬编码词退为兜底）
    mentions_brand = any(w in raw_answer for w in _brand_words(product_id))
    _, rank_ev = dim_rank(raw_answer)
    _, senti_ev = dim_sentiment(raw_answer)
    brand_rank = _parse_rank(rank_ev)
    sentiment = _parse_sentiment(senti_ev)

    snapshot = {
        "collect_path": "c_web",
        "scoring_eligible": True,
        "platform": PLATFORM,
        "model_or_product_version": "未验证",  # R-03：不可得则标注
        "question_id": question_id,
        "question_set_version": question_set_version,
        "raw_answer_full": raw_answer,
        "collected_at": datetime.now(timezone.utc),
        "collect_method": "playwright_c_web",
        "mentions_brand": mentions_brand,
        "brand_rank": brand_rank,
        "sentiment": sentiment,
        "cited_urls": cited_urls,
        "screenshot_path": str(shot_path) if shot_path else None,
        "collect_round": collect_round,
        "is_sample": False,
        "product_id": product_id,
    }
    res = col("eval_snapshots").update_one(
        {"question_id": question_id, "platform": PLATFORM, "collect_round": collect_round},
        {"$set": snapshot},
        upsert=True,
    )
    snapshot["_id"] = res.upserted_id or col("eval_snapshots").find_one(
        {"question_id": question_id, "platform": PLATFORM, "collect_round": collect_round}
    )["_id"]
    return snapshot


def _parse_rank(evidence: str) -> int | None:
    # 从 dim_rank 的 evidence 文本解析位次（简单稳健）
    try:
        return int(evidence.split("位次=")[1])
    except (IndexError, ValueError):
        return None


def _parse_sentiment(evidence: str) -> str:
    if evidence.startswith("正面词"):
        return "positive"
    if evidence.startswith("负面词"):
        return "negative"
    return "neutral"


def inspect_dom(headless: bool = False, test_question: str = "拍照效果好的手机有哪些推荐") -> Path:
    """登录后 dump 真实 DOM（首页 + 发送后），供校正 SELECTORS（R-02）。

    用法：python scripts/run_collect.py --inspect
    产物：artifacts/inspect/doubao_after_login.html、doubao_after_send.html、doubao_candidates.txt
    """
    from playwright.sync_api import sync_playwright

    out = Path(__file__).resolve().parents[3] / "artifacts" / "inspect"
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx, page = _open_page(p, headless)
        page.goto(ENTRY_URL, wait_until="domcontentloaded")
        ensure_login(page, interactive=True)
        time.sleep(2)
        home = out / "doubao_after_login.html"
        home.write_text(page.content(), encoding="utf-8")

        # 启发式发送一条测试问题，dump 发送后 DOM（拿答案区选择器）
        sent = False
        inp = (page.query_selector("textarea")
               or page.query_selector("[contenteditable='true']")
               or page.query_selector("input[type='text']"))
        if inp is not None:
            try:
                tag = inp.get_attribute("contenteditable")
                if tag is not None:
                    inp.click()
                    page.keyboard.type(test_question)
                else:
                    inp.fill(test_question)
                page.keyboard.press("Enter")
                sent = True
                time.sleep(10)  # 等待流式输出
            except Exception as exc:  # noqa: BLE001
                print(f"[inspect] 启发式发送失败: {exc}")
        after = out / "doubao_after_send.html"
        if sent:
            after.write_text(page.content(), encoding="utf-8")

        cand = []
        for sel in ("textarea", "[contenteditable='true']", "input[type='text']", "button",
                    "[class*='send']", "[class*='message']", "[class*='answer']"):
            try:
                cand.append(f"{sel}: {len(page.query_selector_all(sel))}")
            except Exception:  # noqa: BLE001
                cand.append(f"{sel}: err")
        (out / "doubao_candidates.txt").write_text("\n".join(cand), encoding="utf-8")
        ctx.close()

    print(f"[inspect] 首页 DOM: {home}")
    if sent:
        print(f"[inspect] 发送后 DOM: {after}")
    print("[inspect] 候选计数:\n" + "\n".join(cand))
    return home


def _captcha_present(page: Any) -> bool:
    """检测拖拽型人验弹窗（豆包反机器人），含 iframe 内的弹窗。不模拟拖拽（=绕过风控，禁止）。"""
    for frame in page.frames:
        for text in ("拖拽到这里", "请选择所有符合"):
            try:
                loc = frame.locator(f"text={text}")
                if loc.count() > 0 and loc.first.is_visible():
                    return True
            except Exception:  # noqa: BLE001
                pass
    return False


def _wait_captcha(page: Any, wait_s: int = 60) -> bool:
    """等待人工处理验证码；返回是否已通过。"""
    from .assist import pump
    print(f"[captcha] 出现拖拽验证码，等待人工处理（{wait_s}s）…")
    deadline = time.time() + wait_s
    while time.time() < deadline and _captcha_present(page):
        pump(page)  # 文字型验证码可用远程输入；拖滑块用 noVNC 鼠标
        time.sleep(2)
    return not _captcha_present(page)


def _build_and_save(q: dict[str, Any], raw: str, cited: list[str], collect_round: int,
                    shot_path: Any = None) -> dict[str, Any]:
    """由问句+原始答案+引用构造快照并幂等落库，返回带 _id 的快照。空回答拒绝落库。"""
    if not (raw or "").strip():
        raise CollectError("empty_answer")
    mentions = any(w in raw for w in _brand_words(q.get("product_id", "p-huawei-phone")))
    _, rank_ev = dim_rank(raw)
    _, senti_ev = dim_sentiment(raw)
    snap = {
        "collect_path": "c_web",
        "scoring_eligible": True,
        "platform": PLATFORM,
        "model_or_product_version": "未验证",
        "question_id": q["question_id"],
        "question_set_version": q["question_set_version"],
        "raw_answer_full": raw,
        "collected_at": datetime.now(timezone.utc),
        "collect_method": "playwright_c_web",
        "mentions_brand": mentions,
        "brand_rank": _parse_rank(rank_ev),
        "sentiment": _parse_sentiment(senti_ev),
        "cited_urls": cited,
        "screenshot_path": str(shot_path) if shot_path else None,
        "collect_round": collect_round,
        "is_sample": False,
        "product_id": q.get("product_id", "p-huawei-phone"),
    }
    key = {"question_id": q["question_id"], "platform": PLATFORM, "collect_round": collect_round}
    res = col("eval_snapshots").update_one(key, {"$set": snap}, upsert=True)
    snap["_id"] = res.upserted_id or col("eval_snapshots").find_one(key)["_id"]
    return snap


def collect_batch(question_set_version: str = "formal", collect_round: int = 1,
                  headless: bool = False, only_question_id: str | None = None,
                  captcha_grace_s: int = 120, no_tty: bool | None = None,
                  scope: str = "standard", quick_k: int = 2,
                  product_id: str = "p-huawei-phone") -> list[dict[str, Any]]:
    """批量采集：单一持久会话内逐题发送+提取+落库（登录/校验一次）。仅采集 frozen=true 版本。"""
    from playwright.sync_api import sync_playwright

    if no_tty is None:
        # Web 触发（uvicorn 无 TTY）自动走登录等待+远程输入泵；CLI 有 TTY 才用回车交互
        try:
            import sys
            no_tty = not sys.stdin.isatty()
        except Exception:  # noqa: BLE001
            no_tty = True

    qs = list(col("questions").find(live({"question_set_version": question_set_version, "frozen": True,
                                          "product_id": product_id})))
    if scope == "quick":
        # 快速=分层随机抽样：各意图层 A-G 随机抽 quick_k 题（spot check）
        import random
        from collections import defaultdict
        by_layer: dict[str, list] = defaultdict(list)
        for q in qs:
            by_layer[q.get("intent_layer") or "A"].append(q)
        qs = []
        for layer in sorted(by_layer):
            items = by_layer[layer]
            qs.extend(random.sample(items, min(quick_k, len(items))))
    if only_question_id:
        qs = [q for q in qs if q["question_id"] == only_question_id]
    results: list[dict[str, Any]] = []
    with sync_playwright() as p:
        ctx, page = _open_page(p, headless)
        page.goto(ENTRY_URL, wait_until="domcontentloaded")
        if no_tty:
            # 首次登录窗口放宽（noVNC 鼠标+远程输入框打字，手机号+短信要几分钟）
            logged = ensure_login_web(page, timeout_s=captcha_grace_s + 480)
        else:
            logged = ensure_login(page, interactive=True)
            if logged:
                try:
                    page.wait_for_selector(SELECTORS["input_box"], timeout=captcha_grace_s * 1000)
                except Exception:  # noqa: BLE001
                    pass
        if not logged:
            ctx.close()
            raise RuntimeError("未登录/校验未完成，采集中止")

        for q in qs:
            qid = q["question_id"]
            try:
                _reset_conversation(page)  # 每题新建会话，避免上下文污染
                _send_question(page, q["text"])
                raw = _extract_answer(page)  # 验证码未过/没有回答会抛错，下面记为失败，不卡死整批
                cited = _extract_cited(page)
                if os.environ.get("GEO_DUMP_DEBUG"):
                    dbg = Path(__file__).resolve().parents[3] / "artifacts" / "inspect"
                    dbg.mkdir(parents=True, exist_ok=True)
                    (dbg / f"batch_{qid}.html").write_text(page.content(), encoding="utf-8")
                shot_path = SCREENSHOT_DIR / f"{qid}_{PLATFORM}_{collect_round}_{int(time.time())}.png"
                try:
                    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot_path))
                except Exception as exc:  # noqa: BLE001
                    print(f"[shot] {qid}: 截图失败: {exc}")
                    shot_path = None
                snap = _build_and_save(q, raw, cited, collect_round, shot_path)
                results.append({
                    "question_id": qid, "ok": True, "snapshot_id": snap["_id"],
                    "mentions": snap["mentions_brand"], "rank": snap["brand_rank"], "cited": len(cited),
                })
                print(f"[OK] {qid}: mentions={snap['mentions_brand']} rank={snap['brand_rank']} cited={len(cited)}")
            except Exception as exc:  # noqa: BLE001
                results.append({"question_id": qid, "ok": False, "error": str(exc)})
                print(f"[FAIL] {qid}: {exc}")
            _human_pause()  # 题间人类拟真随机间隔
        ctx.close()
    return results