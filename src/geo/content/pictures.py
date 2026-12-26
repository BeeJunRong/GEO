"""图片库和正文配图（docs/08 §12）。每张图写一句说明，写稿时按说明挑，读者和 AI 看到的也是这句说明。

图存进来时统一缩小、重新存一遍，去掉手机记下的拍摄地点。存好以后图不再变，稿子里只记编号、放在第几段后面、当时的说明。
"""
from __future__ import annotations

import hashlib
import io
import uuid
from datetime import datetime, timezone
from typing import Any

from PIL import Image, ImageOps

from ..db import col
from ..publish.accounts import BadInput, PublishError
from ..rag.index import rank
from ..utils.soft_delete import audit, live, soft_delete
from .redlines import blocked
from .review import UNREVIEWED, ReviewError, version_of
from .verifier import ABSOLUTISM_WORDS

POOL = "pictures"
MAX_PICTURES = 200              # 一个品牌最多存几张
MAX_UPLOAD = 10 * 1024 * 1024
MAX_PIXELS = 50_000_000         # 打开以前先看多大，免得一张图占满内存
SIDE, KEEP = 1600, 1024 * 1024  # 长边最多多少像素；存成多大以内，公众号的正文图片不能超过 1 MB
NOTE_MAX = 100
CHOICES = 40                    # 一次最多给模型看几张的说明
PER_ARTICLE = 3


def _note(note: str) -> str:
    note = " ".join(note.split())
    if not note:
        raise BadInput("写一句说明：图里是什么。写稿时按它挑图，读者看不到图时也读它")
    if len(note) > NOTE_MAX:
        raise BadInput(f"说明最多 {NOTE_MAX} 字")
    if bad := [w for w in ABSOLUTISM_WORDS if w in note]:
        raise BadInput(f"说明会跟着图发出去，不能有绝对化用语：{'、'.join(bad)}")
    if hits := blocked(note):
        raise BadInput(f"说明里{hits[0].message}：{hits[0].quote}")
    return note


def _shrink(raw: bytes) -> tuple[bytes, str, tuple[int, int]]:
    """统一存成 JPEG，有透明的存 PNG。返回 (内容, 类型, 宽高)。"""
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as im:
            if im.width * im.height > MAX_PIXELS:
                raise BadInput("这张图片太大了，先缩小到 5000 万像素以内")
            pic = ImageOps.exif_transpose(im)
            clear = pic.has_transparency_data
            pic = pic.convert("RGBA" if clear else "RGB")
    except BadInput:
        raise
    except Exception as exc:  # noqa: BLE001  坏文件报的错五花八门
        raise BadInput("这不是能用的图片。只收 JPG、PNG、WebP") from exc
    pic.thumbnail((SIDE, SIDE))
    if clear:
        pic.save(out := io.BytesIO(), "PNG", optimize=True)
        if out.tell() <= KEEP:
            return out.getvalue(), "image/png", pic.size
        pic = Image.alpha_composite(Image.new("RGBA", pic.size, "white"), pic).convert("RGB")
    for quality in (85, 70, 50, 30):
        pic.save(out := io.BytesIO(), "JPEG", quality=quality)
        if out.tell() <= KEEP:
            break
    return out.getvalue(), "image/jpeg", pic.size


# ---- 图片库 ----

def add(product_id: str, raw: bytes, note: str, user: dict[str, Any]) -> dict[str, Any]:
    note = _note(note)
    if len(raw) > MAX_UPLOAD:
        raise BadInput("一张图片最多 10 MB")
    mark = hashlib.sha256(raw).hexdigest()
    if old := col(POOL).find_one(live({"product_id": product_id, "file_hash": mark}), {"note": 1}):
        raise PublishError(f"这张图已经有了：{old['note']}")
    if col(POOL).count_documents(live({"product_id": product_id})) >= MAX_PICTURES:
        raise PublishError(f"最多存 {MAX_PICTURES} 张，先删掉不用的")
    data, kind, (width, height) = _shrink(raw)
    doc = {"picture_id": f"pic-{uuid.uuid4().hex[:10]}", "product_id": product_id, "note": note, "kind": kind, "width": width, "height": height,
           "file_hash": mark, "data": data, "created_by": user["username"], "created_at": datetime.now(timezone.utc), "deleted_at": None}
    col(POOL).insert_one(doc)
    audit("picture_added", actor=user, target=doc["picture_id"], detail={"note": note, "bytes": len(data)})
    return doc


def update(pic: dict[str, Any], note: str, user: dict[str, Any]) -> None:
    """改说明。已经放进稿子里的还是原来那句，因为审的是那句。"""
    note = _note(note)
    col(POOL).update_one({"picture_id": pic["picture_id"]}, {"$set": {"note": note}})
    audit("picture_updated", actor=user, target=pic["picture_id"], detail={"from": pic["note"], "to": note})


def remove(pic: dict[str, Any], user: dict[str, Any]) -> None:
    soft_delete(POOL, {"picture_id": pic["picture_id"]}, actor=user, action="picture_deleted", target=pic["picture_id"], detail={"note": pic["note"]})


def board(product_id: str) -> list[dict[str, Any]]:
    return list(col(POOL).find(live({"product_id": product_id}), {"_id": 0, "data": 0, "file_hash": 0, "deleted_at": 0}).sort("created_at", -1))


# ---- 稿子里的配图 ----

def choices(product_id: str, question: str) -> list[dict[str, Any]]:
    """给模型挑的图，多了先放和问题最像的。"""
    pics = board(product_id)
    if len(pics) > CHOICES:
        pics = [pics[i] for _, i in rank(question, [p["note"] for p in pics], CHOICES)]
    return pics


def placed(pics: list[dict[str, Any]], where: list[int]) -> list[dict[str, Any]]:
    """存进稿子的样子，按段落排好。"""
    return sorted(({"picture_id": p["picture_id"], "after": n, "note": p["note"]} for p, n in zip(pics, where)), key=lambda x: x["after"])


def gone(images: list[dict[str, Any]]) -> list[str]:
    """稿子里的图有哪些已经从图片库删掉了，返回说明。"""
    left = {p["picture_id"] for p in col(POOL).find(live({"picture_id": {"$in": [x["picture_id"] for x in images]}}), {"picture_id": 1})} if images else set()
    return [x["note"] for x in images if x["picture_id"] not in left]


def put(draft: dict[str, Any], rev: int, rows: list[tuple[str, int]], user: dict[str, Any]) -> int:
    """人选配图：放哪几张、放在第几段后面。图也是稿子的一部分，变了就要重新审。返回现在是第几版。"""
    if draft.get("status") != "approved":
        raise ReviewError("内容还没写成，不能放配图")
    if draft.get("kind") in ("patch", "hub"):
        raise ReviewError("改页面的稿和专题不放配图")
    if len(rows) > PER_ARTICLE or len({i for i, _ in rows}) != len(rows):
        raise BadInput(f"一篇最多放 {PER_ARTICLE} 张，同一张只放一次")
    if any(not 1 <= n <= len(draft["body_paragraphs"]) for _, n in rows):
        raise BadInput("没有这一段，请刷新后再选")
    old = {x["picture_id"]: x for x in draft.get("images") or []}
    mine = {p["picture_id"]: p for p in col(POOL).find(live({"product_id": draft["product_id"], "picture_id": {"$in": [i for i, _ in rows]}}), {"data": 0})}
    if len(mine) != len(rows):
        raise BadInput("有的图片已经不在图片库里了，请刷新后再选")
    images = placed([old.get(i) or mine[i] for i, _ in rows], [n for _, n in rows])
    if images == (draft.get("images") or []):
        return draft.get("rev") or 1
    if not col("content_drafts").update_one({**version_of(draft["draft_id"], rev), "status": "approved"}, {"$set": {
            "images": images, **UNREVIEWED, "rev": rev + 1, "edited_by": user["username"], "edited_at": datetime.now(timezone.utc)}}).matched_count:
        raise ReviewError("内容刚被别人改过，请刷新后再选")
    audit("draft_pictures", actor=user, target=draft["draft_id"], detail={"rev": rev + 1, "pictures": [x["note"] for x in images]})
    return rev + 1
