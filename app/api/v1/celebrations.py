"""Celebrations (app/services/celebrations.py). Behind the "celebrations" switch, except the
art files, which are only pictures."""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_current_active_user, require_admin
from app.core.database import get_database
from app.services import celebrations as svc

router = APIRouter()
admin_router = APIRouter()

PHOTO_HEADERS = {
    "Cache-Control": "public, max-age=604800",
    "Content-Security-Policy": "default-src 'none'",
    "X-Content-Type-Options": "nosniff",
}
SVG_HEADERS = {
    "Cache-Control": "public, max-age=604800",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    "X-Content-Type-Options": "nosniff",
}


def _raise(e: svc.CelebrationError):
    raise HTTPException(status_code=e.status, detail=e.message)


async def _db():
    db = get_database()
    if not await svc.on(db):
        raise HTTPException(status_code=404, detail="Not found")
    return db


@router.get("/art/{name}")
async def art(name: str):
    p = svc.art_path(name)
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    data = p.read_bytes()
    if p.suffix == ".webp":
        if not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):   # only real WebP pictures go out
            raise HTTPException(status_code=404, detail="Not found")
        return Response(content=data, media_type="image/webp", headers=PHOTO_HEADERS)
    return Response(content=data, media_type="image/svg+xml", headers=SVG_HEADERS)


@router.get("/upcoming")
async def upcoming(tz: int = Query(0, ge=-720, le=840), lang: Optional[str] = Query(None, max_length=3),
                   limit: int = Query(3, ge=1, le=250), all: bool = Query(False),
                   me: str = Depends(get_current_active_user)):
    return {"items": await svc.upcoming(await _db(), me, tz=tz, lang=lang, limit=limit, all_of_them=all)}


@router.get("/passport")
async def passport(me: str = Depends(get_current_active_user)):
    return await svc.passport(await _db(), me)


@router.get("/{slug}")
async def one(slug: str, tz: int = Query(0, ge=-720, le=840), lang: Optional[str] = Query(None, max_length=3),
              me: str = Depends(get_current_active_user)):
    try:
        return await svc.page(await _db(), me, slug[:70], tz=tz, lang=lang)
    except svc.CelebrationError as e:
        _raise(e)


@router.get("/{slug}/posts")
async def posts(slug: str, skip: int = Query(0, ge=0, le=1000), limit: int = Query(20, ge=1, le=50),
                me: str = Depends(get_current_active_user)):
    try:
        return {"items": await svc.posts(await _db(), slug[:70], skip=skip, limit=limit, viewer_id=me)}
    except svc.CelebrationError as e:
        _raise(e)


class StampIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    via: Literal["greeting", "quiz"]


@router.post("/{slug}/stamp")
async def stamp(slug: str, body: StampIn, me: str = Depends(get_current_active_user)):
    try:
        return await svc.stamp(await _db(), me, slug[:70], body.via)
    except svc.CelebrationError as e:
        _raise(e)


class RemindIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool
    tz: int = Field(0, ge=-720, le=840)
    lang: Optional[str] = Field(None, max_length=3)


@router.post("/{slug}/remind")
async def remind(slug: str, body: RemindIn, me: str = Depends(get_current_active_user)):
    try:
        return await svc.remind(await _db(), me, slug[:70], body.on, tz=body.tz, lang=body.lang)
    except svc.CelebrationError as e:
        _raise(e)


# ------------------------------------------------------------------ admin (works with the switch off)

class AdminIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Optional[str] = Field(None, max_length=200)
    date: Optional[str] = Field(None, max_length=10)
    days: Optional[int] = None
    date_is: Optional[str] = None
    confirmed: Optional[bool] = None
    kind: Optional[str] = None
    countries: Optional[list] = None
    hashtag: Optional[str] = Field(None, max_length=40)
    greetings: Optional[dict] = None
    challenge_id: Optional[str] = None
    ready: Optional[bool] = None
    paused: Optional[bool] = None
    adult_shelf: Optional[bool] = None
    faith: Optional[bool] = None
    note: Optional[str] = Field(None, max_length=600)


@admin_router.get("")
async def admin_list(admin: str = Depends(require_admin)):
    return {"items": await svc.admin_list(get_database())}


@admin_router.post("/import")
async def admin_import(admin: str = Depends(require_admin)):
    return await svc.import_seed(get_database(), admin)


@admin_router.put("/{slug}")
async def admin_save(slug: str, body: AdminIn, admin: str = Depends(require_admin)):
    try:
        return await svc.admin_save(get_database(), admin, slug[:70], body.model_dump(exclude_unset=True))
    except svc.CelebrationError as e:
        _raise(e)
