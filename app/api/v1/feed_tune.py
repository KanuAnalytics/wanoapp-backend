"""Tune my feed and the country list (app/services/feed_tune.py). Each part
is 404 while its switch is off."""

from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_current_active_user
from app.core.database import get_database
from app.services import creator_push
from app.services import feed_tune as svc

router = APIRouter()


class TuneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    more: List[str] = Field(default_factory=list, max_length=20)
    less: List[str] = Field(default_factory=list, max_length=20)
    countries: List[str] = Field(default_factory=list, max_length=20)


@router.get("/tune")
async def get_tune(me: str = Depends(get_current_active_user)):
    db = get_database()
    await creator_push.require(db, svc.TUNE_SWITCH)
    return await svc.get(db, me)


@router.put("/tune")
async def put_tune(body: TuneIn, me: str = Depends(get_current_active_user)):
    db = get_database()
    await creator_push.require(db, svc.TUNE_SWITCH)
    return await svc.put(db, me, body.model_dump())


@router.get("/countries")
async def countries():
    db = get_database()
    await creator_push.require(db, svc.HOP_SWITCH)
    return {"countries": await svc.countries(db)}
