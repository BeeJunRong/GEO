"""豆包 C 端采集器（Playwright）。

⚠️⚠️ 未验证（铁律 3）⚠️⚠️
- R-01 反爬/验证码行为：未实测。
- R-02 页面选择器（SELECTORS）：占位猜测，**未经真实页面确认**，须实测校正。
- R-03 平台/模型版本可得性：未实测，不可得则落库标「未验证」。
本模块为设计实现；须在实际登录环境跑通、确认选择器后，方可声称可用。
验证方法：`python scripts/run_collect.py --question q-0001 --headless false`，人工登录一次，确认能取到原始 answer。

登录口径（你已确认）：未登录 -> 暂停提示用户交互登录 -> 登录后会话入库复用。
采集由任务表驱动（geo.jobs）：open_session 打开一次浏览器，执行进程逐条领取问题来问。
采集路径：collect_path=c_web，scoring_eligible=true（仅 C 端进评分）。
"""
from __future__ import annotations

import os
import random
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ..db import col
from ..jobs import quota
from ..report.sources import site
from .answers import Answer, CollectError, save_answer
from .platforms import DEFAULT_REPEATS  # noqa: F401  （别处从这里拿）

ENTRY_URL = "https://www.doubao.com/chat/"
PLATFORM = "doubao"
MODEL = "未验证"              # 网页上看不到用的是哪个模型
MAX_CONSECUTIVE_FAILS = 5    # 连续失败这么多次就停止本轮，多半是验证码没人处理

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

OFFLINE = False  # 采集机上为真：那台电脑连不到数据库，次数和间隔由服务器记，人就坐在浏览器前面

INSPECT_DIR = Path(__file__).resolve().parents[3] / "artifacts" / "inspect"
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


def has_browser() -> bool:
    """这台机器上有没有浏览器。部署镜像里没有装，只能采 API。"""
    if exe := _chromium_exe():
        return Path(exe).exists()
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            return Path(p.chromium.executable_path).exists()
    except Exception:  # noqa: BLE001  # Playwright 自己都起不来，浏览器也打不开
        return False


def _open_page(p: Any, headless: bool):
    """持久化 profile + 降低自动化特征。

    - 去 --enable-automation / AutomationControlled：让拖拽验证码按正常浏览器渲染（人手可拖）。
    - 持久化 user_data_dir：登录+校验会话跨运行复用，减少验证码触发。
    """
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    if not headless and sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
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
    """只记 Cookie 条数和时间，不存内容。登录状态在 BROWSER_PROFILE_DIR，是浏览器自己的文件。"""
    if OFFLINE:
        return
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


def _pump(page: Any) -> None:
    """把网页上「远程输入」的字送进浏览器。采集机前面坐着人，直接用键盘。"""
    if not OFFLINE:
        from .assist import pump
        pump(page)


def ensure_login_web(page: Any, timeout_s: int = 480) -> bool:
    """无 TTY 登录模式（Web 触发采集用）：等待输入框出现=登录+校验完成，不依赖按回车。

    等待期间 pump 远程输入队列（noVNC 键盘不可用，用户在 Web「远程输入」框打字）。
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            page.wait_for_selector(SELECTORS["input_box"], timeout=3000)
            return True
        except Exception:  # noqa: BLE001
            _pump(page)
    return False


def _send_question(page: Any, text: str) -> None:
    """实测：ProseMirror 输入框 click+type，回车发送。"""
    inp = page.query_selector(SELECTORS["input_box"])
    if inp is None:
        raise RuntimeError("未找到输入框")
    inp.click()
    page.keyboard.type(text)
    page.keyboard.press("Enter")


def _last_answer(page: Any) -> str:
    """当前页面最后一条助手消息文本；没有则空串。角色候选 ASSISTANT_ROLE_SELS。"""
    for sel in ASSISTANT_ROLE_SELS:
        els = page.query_selector_all(sel)
        if els:
            return els[-1].inner_text() or ""
    return ""


def _extract_answer(page: Any, usage: dict[str, int], timeout_s: int = 120, captcha_wait_s: int = 60) -> str:
    """等待助手答案流式稳定后提取最后一条。每弹一次验证码，usage["captcha"] 加一。

    验证码可能在发送后几秒才弹出，所以等待期间持续检测。
    验证码未过、没有回答、超时仍在输出，都抛 CollectError，由调用方记失败。
    """
    last, stable = "", False
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _captcha_present(page):
            usage["captcha"] += 1
            if not _wait_captcha(page, captcha_wait_s):
                raise CollectError("captcha_unresolved_skipped", pause="captcha")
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
    """从助手消息及来源面板提取引用 URL（R-15）。没抓到返回空列表，不等于没有引用，见 _sources_status。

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


def _sources_status(cited: list[str]) -> str:
    """一个来源链接都没抓到时，分不清是没有引用还是来源面板没点开，按没拿到来源记。docs/27 §6.3。"""
    return "ok" if any(map(site, cited)) else "unavailable"


def inspect_dom(headless: bool = False, test_question: str = "拍照效果好的手机有哪些推荐") -> Path:
    """登录后 dump 真实 DOM（首页 + 发送后），供校正 SELECTORS（R-02）。会真的发一条，所以要确认，也算限额。

    用法：python scripts/run_collect.py --inspect
    产物：artifacts/inspect/doubao_after_login.html、doubao_after_send.html、doubao_candidates.txt
    """
    from playwright.sync_api import sync_playwright

    from ..jobs.store import PAUSE_REASONS, JobError
    from ..jobs.worker import typed_yes

    if not typed_yes("会向豆包真实发送 1 条，算进今天的次数。输入 y 继续："):
        raise JobError("没有确认，不发送")
    out = INSPECT_DIR
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx, page = _open_page(p, headless)
        page.goto(ENTRY_URL, wait_until="domcontentloaded")
        logged_in = ensure_login(page, interactive=True)
        time.sleep(2)
        home = out / "doubao_after_login.html"
        home.write_text(page.content(), encoding="utf-8")

        # 启发式发送一条测试问题，dump 发送后 DOM（拿答案区选择器）
        sent = False
        inp = (page.query_selector("textarea")
               or page.query_selector("[contenteditable='true']")
               or page.query_selector("input[type='text']"))
        if not logged_in:
            print("[inspect] 没有登录，不发送")
            inp = None
        if inp is not None:
            time.sleep(quota.web_gap(PLATFORM))
            if stop := quota.take(PLATFORM):
                print(f"[inspect] 没有发送：{PAUSE_REASONS[stop]}")
                inp = None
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
                quota.mark_sent(PLATFORM)
                time.sleep(10)  # 等待流式输出
            except Exception as exc:  # noqa: BLE001
                if not sent:
                    quota.give_back(PLATFORM)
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
    print(f"[captcha] 出现拖拽验证码，等待人工处理（{wait_s}s）…")
    deadline = time.time() + wait_s
    while time.time() < deadline and _captcha_present(page):
        _pump(page)  # 文字型验证码可用远程输入；拖滑块用 noVNC 鼠标
        time.sleep(2)
    return not _captcha_present(page)


def _build_and_save(q: dict[str, Any], raw: str, cited: list[str], collect_round: int,
                    shot_path: Any = None) -> dict[str, Any]:
    """不经任务表，直接存一条豆包回答。"""
    return save_answer(q, Answer(raw, MODEL, cited, cited_urls_status=_sources_status(cited),
                                 screenshot_path=str(shot_path) if shot_path else None), PLATFORM, collect_round)


def _is_rate_notice(text: str) -> bool:
    """「操作太频繁」这类提示不是回答，存下来会被当成没提到品牌。具体文案没有实测过。"""
    return len(text) < 60 and re.search(r"(过于|太)频繁", text) is not None


def _screenshot(page: Any, question_id: str, collect_round: int) -> str | None:
    path = SCREENSHOT_DIR / f"{question_id}_{PLATFORM}_{collect_round}_{int(time.time())}.png"
    try:
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path))
        return str(path)
    except Exception as exc:  # noqa: BLE001
        print(f"[shot] {question_id}: 截图失败: {exc}")
        return None


def _ask(page: Any, task: dict[str, Any]) -> Answer:
    """在已登录的页面里问一句。没采到就抛 CollectError。"""
    t0 = time.monotonic()
    _reset_conversation(page)  # 每题新建会话，避免上下文污染
    _send_question(page, task["text"])
    task["sent_at"] = time.monotonic()
    if not OFFLINE:
        quota.mark_sent(PLATFORM)
    usage = {"captcha": 0}
    try:
        raw = _extract_answer(page, usage)
        if _is_rate_notice(raw):
            raise CollectError("rate_limited", pause="rate_limited")
        cited = _extract_cited(page)
    except Exception as exc:
        exc.usage = usage  # 不管哪一步出错，弹过的验证码都要记上
        raise
    if os.environ.get("GEO_DUMP_DEBUG"):
        INSPECT_DIR.mkdir(parents=True, exist_ok=True)
        (INSPECT_DIR / f"batch_{task['question_id']}.html").write_text(page.content(), encoding="utf-8")
    return Answer(raw, MODEL, cited, usage=usage, latency_s=round(time.monotonic() - t0, 2),
                  cited_urls_status=_sources_status(cited),
                  screenshot_path=_screenshot(page, task["question_id"], task["collect_round"]))


def _login(page: Any, no_tty: bool, captcha_grace_s: int = 120) -> bool:
    if no_tty:
        # 首次登录窗口放宽（noVNC 鼠标+远程输入框打字，手机号+短信要几分钟）
        return ensure_login_web(page, timeout_s=captcha_grace_s + 480)
    if not ensure_login(page, interactive=True):
        return False
    try:
        page.wait_for_selector(SELECTORS["input_box"], timeout=captcha_grace_s * 1000)
    except Exception:  # noqa: BLE001
        pass
    return True


@contextmanager
def open_session(headless: bool = False, no_tty: bool = True) -> Iterator[Callable[[dict[str, Any]], Answer]]:
    """打开浏览器并登录一次，交出提问函数；整个任务共用这一个会话。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx, page = _open_page(p, headless)
        try:
            page.goto(ENTRY_URL, wait_until="domcontentloaded")
            if not _login(page, no_tty):
                raise CollectError("login_required", pause="login")
            yield lambda task: _ask(page, task)
        finally:
            ctx.close()


def collect_batch(question_set_version: str = "formal", **kwargs: Any) -> list[dict[str, Any]]:
    """命令行采集豆包：和网页发起的走同一张任务表、同一套限额。参数见 geo.jobs.worker.collect_now。"""
    from ..jobs.worker import collect_now
    return collect_now(question_set_version, PLATFORM, **kwargs)
