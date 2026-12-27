"""Language feeds and the spoken language of a post (app/services/language_hop.py).
404 while the "language_hop" switch is off."""

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_current_active_user
from app.core.database import get_database
from app.services import creator_push
from app.services import language_hop as svc

router = APIRouter()


class SpokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spoken: Optional[str] = None


@router.get("/languages")
async def languages():
    """Every language a creator can pick when posting."""
    db = get_database()
    await creator_push.require(db, svc.SWITCH)
    return {"languages": svc.choices()}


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
