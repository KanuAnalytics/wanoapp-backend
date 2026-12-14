"""Show me: ask a place or a creator to film something (app/services/show_me.py).
Everything is behind the "show_me" switch; while it's off every route is 404."""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from app.api.deps import get_current_active_user, get_viewer_or_none, require_admin
from app.core.database import get_database
from app.services import show_me as svc

router = APIRouter()


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: StrictStr = Field(max_length=400)
    place_id: Optional[StrictStr] = Field(None, max_length=80)
    creator_id: Optional[StrictStr] = Field(None, max_length=40)
    show_name: StrictBool = False


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: StrictStr = Field(max_length=40)


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Literal["spam", "harassment", "unsafe", "private", "nudity", "other"]


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_requests: Optional[StrictBool] = None
    show_name: Optional[StrictBool] = None


class WebVoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    who: StrictStr = Field(min_length=8, max_length=64)


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "remove"]


async def _db():
    db = get_database()
    await svc.require(db)
    return db


@router.post("/requests", status_code=201)
async def ask(body: AskIn, me: str = Depends(get_current_active_user)):
    return await svc.create(await _db(), me, text=body.text, place_id=body.place_id, creator_id=body.creator_id,
                            show_name=body.show_name)


@router.get("/requests")
async def list_for(place_id: Optional[str] = Query(None, max_length=80), creator_id: Optional[str] = Query(None, max_length=40),
                   q: str = Query("", max_length=200), me: Optional[str] = Depends(get_viewer_or_none)):
    return {"requests": await svc.similar(await _db(), text=q, place_id=place_id, creator_id=creator_id, me_id=me)}


@router.get("/requests/mine")
async def my_requests(me: str = Depends(get_current_active_user)):
    return {"requests": await svc.mine(await _db(), me)}


@router.post("/requests/{rid}/vote")
async def vote(rid: str, me: str = Depends(get_current_active_user)):
    return await svc.vote(await _db(), me, rid, True)


@router.delete("/requests/{rid}/vote")
async def unvote(rid: str, me: str = Depends(get_current_active_user)):
    return await svc.vote(await _db(), me, rid, False)


@router.delete("/requests/{rid}")
async def delete(rid: str, me: str = Depends(get_current_active_user)):
    return await svc.delete_mine(await _db(), me, rid)


@router.get("/inbox")
async def inbox(me: str = Depends(get_current_active_user)):
    return await svc.for_creator(await _db(), me)


@router.post("/requests/{rid}/claim")
async def claim(rid: str, me: str = Depends(get_current_active_user)):
    return await svc.claim(await _db(), me, rid)


@router.post("/requests/{rid}/dismiss")
async def dismiss(rid: str, me: str = Depends(get_current_active_user)):
    return await svc.dismiss(await _db(), me, rid)


@router.post("/requests/{rid}/report")
async def report(rid: str, body: ReportIn, me: str = Depends(get_current_active_user)):
    return await svc.report(await _db(), me, rid, body.reason)


@router.post("/requests/{rid}/answer")
async def answer(rid: str, body: AnswerIn, me: str = Depends(get_current_active_user)):
    return await svc.answer(await _db(), me, rid, body.video_id)


@router.get("/answers")
async def my_answers(me: str = Depends(get_current_active_user)):
    return await svc.my_answers(await _db(), me)


@router.post("/answers/{video_id}/seen")
async def seen(video_id: str, me: str = Depends(get_current_active_user)):
    return await svc.seen(await _db(), me, video_id)


@router.get("/settings")
async def get_settings(me: str = Depends(get_current_active_user)):
    return await svc.settings(await _db(), me)


@router.put("/settings")
async def put_settings(body: SettingsIn, me: str = Depends(get_current_active_user)):
    return await svc.settings(await _db(), me, body.allow_requests, body.show_name)


# The WhatsApp page: anyone, no account.
@router.get("/public/{rid}")
async def public_get(rid: str):
    return await svc.public_get(await _db(), rid)


@router.post("/public/{rid}/vote")
async def public_vote(rid: str, body: WebVoteIn):
    return await svc.web_vote(await _db(), rid, body.who)


# Admin (works with the switch off, so the team can look before turning it on).
@router.get("/admin")
async def admin_view(_: str = Depends(require_admin)):
    return await svc.admin_view(get_database())


@router.post("/admin/{rid}")
async def admin_decide(rid: str, body: DecideIn, _: str = Depends(require_admin)):
    return await svc.admin_decide(get_database(), rid, body.action)
