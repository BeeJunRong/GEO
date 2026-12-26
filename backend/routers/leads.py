"""客户留言：读者打开的那一页，和后台看留言的接口。docs/32 §1。"""
from __future__ import annotations

import html
import io
from typing import Any, Literal

import openpyxl
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from geo.publish.accounts import BadInput
from geo.utils.soft_delete import audit, live
from geo.work import leads

from ..deps import ADMIN, OPERATOR, check_doc, check_product, col, require_role

router = APIRouter(tags=["leads"])
_SEE = require_role(ADMIN, OPERATOR)

# ---- 读者看到的页面：没有脚本，别的网站可以把它嵌进去 ----
HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors *"}
WORDS = {
    "zh": {"lang": "zh-CN", "name": "怎么称呼", "contact": "电话、微信或邮箱", "message": "想问什么", "need": "必填", "send": "发送",
           "done": "收到了", "done2": "我们会用你留的方式联系你。", "gone": "这张表现在不收留言", "gone2": "请到网站上找别的联系方式。",
           "agree": "我同意{owner}为了回复这次咨询，使用我填的称呼、联系方式和内容。最多保存 {days} 天，到期删除。想提前删除或查询，联系：{contact}",
           "bad": {"long": "写得太长了，请短一点", "contact": "联系方式不完整，请写清楚电话、微信或邮箱", "agree": "要勾选同意，我们才能收下", "many": "现在留言的人太多，请过一会儿再发"}},
    "en": {"lang": "en", "name": "Your name", "contact": "Phone or email", "message": "How can we help?", "need": "required", "send": "Send",
           "done": "Thank you", "done2": "We have received your message and will get back to you.", "gone": "This form is closed", "gone2": "Please find another way to contact us on our website.",
           "agree": "I agree that {owner} may use the name, contact details and message I enter here to answer this enquiry. They are kept for up to {days} days, then deleted. To have them deleted sooner or to ask about them, contact: {contact}",
           "bad": {"long": "That is too long. Please shorten it.", "contact": "Please enter a full phone number or email address.", "agree": "Please tick the box so that we can accept your message.", "many": "Too many messages right now. Please try again in a few minutes."}},
}
STYLE = ("body{margin:0;font:16px/1.6 system-ui,sans-serif;color:#1c2333;background:#fff}main{max-width:460px;margin:0 auto;padding:24px 20px}h1{font-size:20px;margin:0 0 6px}p{margin:0 0 16px;color:#5a6478}"
         "label{display:block;margin:0 0 14px;font-size:14px}input[type=text],textarea{box-sizing:border-box;width:100%;margin-top:4px;padding:10px 12px;border:1px solid #c9d1df;border-radius:8px;font:inherit}"
         ".ok{display:flex;gap:8px;align-items:flex-start;font-size:13px;color:#5a6478}.ok input{margin-top:4px}.no{position:absolute;left:-9999px}.bad{color:#b3261e;font-size:14px}"
         "button{padding:10px 26px;border:0;border-radius:8px;background:#1f5eff;color:#fff;font:inherit;cursor:pointer}")


def _page(w: dict[str, Any], title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"<!DOCTYPE html><html lang='{w['lang']}'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                        f"<title>{html.escape(title)}</title><style>{STYLE}</style><main>{body}</main></html>", status_code=status, headers=HEADERS)


def _gone() -> HTMLResponse:
    w = WORDS["zh"]
    return _page(w, w["gone"], f"<h1>{w['gone']}</h1><p>{w['gone2']}</p><h1 lang='en'>{WORDS['en']['gone']}</h1><p lang='en'>{WORDS['en']['gone2']}</p>", 404)


def _notice(f: dict[str, Any]) -> str:
    return WORDS[f["lang"]]["agree"].format(owner=f["owner"], days=f["keep_days"], contact=f["contact"])


def _show(f: dict[str, Any], a: str, came_from: str, was: dict[str, str] | None = None, bad: str = "", status: int = 200) -> HTMLResponse:
    w, e, was = WORDS[f["lang"]], html.escape, was or {}

    def line(k: str, need: bool = False) -> str:
        return (f"<label>{w[k]}{'（' + w['need'] + '）' if need and f['lang'] == 'zh' else ' (' + w['need'] + ')' if need else ''}"
                f"<input type='text' name='{k}' maxlength='{leads.LIMITS[k]}' value='{e(was.get(k, ''))}'{' required' if need else ''}></label>")
    return _page(w, f["title"], (
        f"<h1>{e(f['title'])}</h1>" + (f"<p>{e(f['intro'])}</p>" if f["intro"] else "") + (f"<p class='bad' role='alert'>{w['bad'][bad]}</p>" if bad else "")
        + f"<form method='post' action='{leads.PATH}'><input type='hidden' name='k' value='{e(f['key'])}'><input type='hidden' name='a' value='{e(a)}'><input type='hidden' name='r' value='{e(came_from)}'>"
        + line("name") + line("contact", True) + f"<label>{w['message']}<textarea name='message' rows='4' maxlength='{leads.LIMITS['message']}'>{e(was.get('message', ''))}</textarea></label>"
        + "<label class='no' aria-hidden='true'>Website<input type='text' name='website' tabindex='-1' autocomplete='off'></label>"
        + f"<label class='ok'><input type='checkbox' name='agree' value='1' required><span>{e(_notice(f))}</span></label><button>{w['send']}</button></form>"), status)


@router.get("/form")
def get_form(k: str = Query("", max_length=60), a: str = Query("", max_length=64), referer: str = Header("", max_length=2000)) -> HTMLResponse:
    f = leads.open_form(k)
    return _show(f, a, referer) if f else _gone()


@router.post("/form")
def post_form(k: str = Form("", max_length=60), a: str = Form("", max_length=64), r: str = Form("", max_length=2000), name: str = Form("", max_length=400),
              contact: str = Form("", max_length=1000), message: str = Form("", max_length=10000), website: str = Form("", max_length=1000), agree: str = Form("", max_length=5)) -> HTMLResponse:
    """不用登录。能不能收、收多少在 leads.receive 里管。"""
    if not (f := leads.open_form(k)):
        return _gone()
    given = {"name": name, "contact": contact, "message": message}
    try:
        leads.receive(f, given, agreed=bool(agree), trap=website, notice=_notice(f), draft_id=a, came_from=r)
    except BadInput as exc:
        return _show(f, a, r, given, str(exc), 422)
    except leads.TooMany:
        return _show(f, a, r, given, "many", 429)
    w = WORDS[f["lang"]]
    return _page(w, w["done"], f"<h1>{w['done']}</h1><p>{w['done2']}</p>")


# ---- 后台 ----
class FormIn(BaseModel):
    title: str = Field(max_length=60)
    intro: str = Field("", max_length=300)
    owner: str = Field(max_length=80)
    contact: str = Field(max_length=100)
    public_url: str = Field(max_length=200)
    keep_days: int = 180
    lang: Literal["zh", "en"] = "zh"


class NewForm(FormIn):
    product_id: str


class FormChange(BaseModel):
    title: str | None = Field(None, max_length=60)
    intro: str | None = Field(None, max_length=300)
    owner: str | None = Field(None, max_length=80)
    contact: str | None = Field(None, max_length=100)
    public_url: str | None = Field(None, max_length=200)
    keep_days: int | None = None
    lang: Literal["zh", "en"] | None = None
    on: bool | None = None


def _form(form_id: str, user: dict[str, Any]) -> dict[str, Any]:
    if not (f := check_doc("lead_forms", live({"form_id": form_id}), user)):
        raise HTTPException(status_code=404, detail="没有这张表，可能已经删了")
    return f


def _lead(lead_id: str, user: dict[str, Any]) -> dict[str, Any]:
    if not (x := check_doc("leads", live({"lead_id": lead_id}), user)):
        raise HTTPException(status_code=404, detail="没有这条留言")
    return x


@router.get("/leads")
def get_leads(product_id: str = Query(...), user: dict = Depends(_SEE)) -> dict[str, Any]:
    check_product(product_id, user)
    return leads.board(product_id)


@router.post("/leads/forms")
def post_lead_form(b: NewForm, user: dict = Depends(_SEE)) -> dict[str, str]:
    check_product(b.product_id, user)
    return {"form_id": leads.add_form(b.product_id, b.model_dump(exclude={"product_id"}), user)["form_id"]}


@router.put("/leads/forms/{form_id}")
def put_lead_form(form_id: str, b: FormChange, user: dict = Depends(_SEE)) -> dict[str, bool]:
    leads.change_form(_form(form_id, user), b.model_dump(exclude_none=True), user)
    return {"ok": True}


@router.delete("/leads/forms/{form_id}")
def delete_lead_form(form_id: str, user: dict = Depends(_SEE)) -> dict[str, bool]:
    leads.drop_form(_form(form_id, user), user)
    return {"ok": True}


class Follow(BaseModel):
    status: Literal["new", "doing", "won", "lost", "junk"] | None = None
    note: str | None = Field(None, max_length=500)


@router.put("/leads/{lead_id}")
def put_lead(lead_id: str, b: Follow, user: dict = Depends(_SEE)) -> dict[str, bool]:
    leads.follow(_lead(lead_id, user), b.status, b.note, user)
    return {"ok": True}


@router.delete("/leads/{lead_id}")
def delete_lead(lead_id: str, user: dict = Depends(_SEE)) -> dict[str, bool]:
    """抹掉姓名、联系方式和内容，找不回来。"""
    leads.erase(_lead(lead_id, user), user)
    return {"ok": True}


@router.get("/leads/export")
def get_leads_export(product_id: str = Query(...), user: dict = Depends(_SEE)) -> Response:
    check_product(product_id, user)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["时间（UTC）", "状态", "称呼", "联系方式", "内容", "备注", "哪篇文章带来的", "来自网站"])
    rows = [x for x in leads.board(product_id)["leads"] if not x["erased"]]
    for x in rows:
        ws.append([f"{x['at']:%Y-%m-%d %H:%M}", leads.STATUS[x["status"]], x["name"], x["contact"], x["message"], x["note"], x["article"], x["came_from"]])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.data_type = "s"  # 读者写的内容以 = 开头也只当文字，不当公式
    wb.save(out := io.BytesIO())
    audit("leads_exported", actor=user, target=product_id, detail={"n": len(rows)})
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": "attachment; filename=leads.xlsx"})
