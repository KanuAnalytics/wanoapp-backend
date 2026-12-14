"""Find friends and invites (app/services/find_friends.py), behind "find_friends"."""

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from app.api.deps import get_current_active_user
from app.core.database import get_database
from app.services import find_friends as svc

router = APIRouter()


class MatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hashes: List[StrictStr] = Field(max_length=svc.MATCH_MAX)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    findable: Optional[StrictBool] = None


class JoinedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: StrictStr = Field(max_length=40)


async def _db():
    db = get_database()
    await svc.require(db)
    return db


@router.post("/match")
async def match(body: MatchIn, me: str = Depends(get_current_active_user)):
    return await svc.match(await _db(), me, body.hashes)


@router.get("/settings")
async def get_settings(me: str = Depends(get_current_active_user)):
    return await svc.settings(await _db(), me)


@router.put("/settings")
async def put_settings(body: SettingsIn, me: str = Depends(get_current_active_user)):
    return await svc.settings(await _db(), me, body.findable)


@router.get("/invite")
async def invite(me: str = Depends(get_current_active_user)):
    return await svc.invite_code(await _db(), me)


@router.post("/joined")
async def joined(body: JoinedIn, me: str = Depends(get_current_active_user)):
    return await svc.joined(await _db(), me, body.code)
