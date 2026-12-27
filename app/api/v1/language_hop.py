"""Language feeds and the spoken language of a post (app/services/language_hop.py).
404 while the "language_hop" switch is off."""

from typing import Optional

from bson import ObjectId

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from fastapi import HTTPException

from app.api.deps import get_current_active_user, get_current_user, oauth2_scheme_optional
from app.core.database import get_database
from app.services import creator_push
from app.services import language_hop as svc

router = APIRouter()


async def _viewer(token: Optional[str] = Depends(oauth2_scheme_optional)) -> Optional[str]:
    """The signed-in viewer, or None (signed out or a bad token): only used to order the list."""
    if not token:
        return None
    try:
        return await get_current_user(token)
    except HTTPException:
        return None


class SpokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spoken: Optional[str] = None


@router.get("/languages")
async def languages(me: Optional[str] = Depends(_viewer)):
    """Every language a creator can pick when posting, their country's first."""
    db = get_database()
    await creator_push.require(db, svc.SWITCH)
    country = None
    if me and ObjectId.is_valid(str(me)):
        u = await db.users.find_one({"_id": ObjectId(str(me))}, {"localization.country": 1}) or {}
        loc = u.get("localization") if isinstance(u.get("localization"), dict) else {}
        country = loc.get("country") if isinstance(loc.get("country"), str) else None
    return {"languages": svc.choices(country)}


@router.get("/feeds")
async def feeds():
    """Languages with a full feed, for the list next to the countries."""
    db = get_database()
    await creator_push.require(db, svc.SWITCH)
    return {"languages": await svc.feeds(db)}


@router.put("/videos/{video_id}")
async def set_spoken(video_id: str, body: SpokenIn, me: str = Depends(get_current_active_user)):
    db = get_database()
    await creator_push.require(db, svc.SWITCH)
    return await svc.set_for_post(db, me, video_id, body.spoken)
