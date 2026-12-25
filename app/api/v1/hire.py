"""Hire a creator (app/services/hire.py). Everything is behind the "hire"
switch; while it's off every route is 404."""

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from app.api.deps import get_current_active_user, require_admin
from app.core.database import get_database
from app.services import hire as svc

router = APIRouter()


class JobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: StrictStr = Field(max_length=600)
    pay: StrictInt
    currency: StrictStr = Field(max_length=4)
    place_id: Optional[StrictStr] = Field(None, max_length=80)
    level: Literal["ready", "pro"] = "ready"
    # hire_front: a job for one Hire-ready creator (from their profile)
    invite: Optional[StrictStr] = Field(None, max_length=40)


class ApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: StrictStr = Field("", max_length=400)


class PickIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    creator_id: StrictStr = Field(max_length=40)


class DeliverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: StrictStr = Field(max_length=40)


class RateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    good: StrictBool


class DoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    good: StrictBool
    on_time: Optional[StrictBool] = None


class ReelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_ids: List[StrictStr] = Field(max_length=6)


class ReelDecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline"]
    reasons: List[StrictStr] = Field(default_factory=list, max_length=5)


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Literal["scam", "asks_money", "unsafe", "spam", "other"]


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "remove"]


async def _db():
    db = get_database()
    await svc.require(db)
    return db


@router.post("/jobs", status_code=201)
async def post_job(body: JobIn, me: str = Depends(get_current_active_user)):
    return await svc.create(await _db(), me, text=body.text, pay=body.pay, currency=body.currency,
                            place_id=body.place_id, level=body.level, invite=body.invite)


@router.get("/jobs")
async def jobs(me: str = Depends(get_current_active_user)):
    return await svc.for_creator(await _db(), me)


@router.get("/jobs/mine")
async def my_jobs(me: str = Depends(get_current_active_user)):
    return await svc.mine(await _db(), me)


@router.get("/jobs/applied")
async def applied(me: str = Depends(get_current_active_user)):
    return await svc.applied(await _db(), me)


@router.get("/jobs/{jid}")
async def one(jid: str, me: str = Depends(get_current_active_user)):
    return await svc.one(await _db(), me, jid)


@router.post("/jobs/{jid}/apply")
async def apply(jid: str, body: ApplyIn, me: str = Depends(get_current_active_user)):
    return await svc.apply(await _db(), me, jid, body.note)


@router.delete("/jobs/{jid}/apply")
async def withdraw(jid: str, me: str = Depends(get_current_active_user)):
    return await svc.withdraw(await _db(), me, jid)


@router.post("/jobs/{jid}/pick")
async def pick(jid: str, body: PickIn, me: str = Depends(get_current_active_user)):
    return await svc.pick(await _db(), me, jid, body.creator_id)


@router.post("/jobs/{jid}/unpick")
async def unpick(jid: str, me: str = Depends(get_current_active_user)):
    return await svc.unpick(await _db(), me, jid)


@router.post("/jobs/{jid}/close")
async def close(jid: str, me: str = Depends(get_current_active_user)):
    return await svc.close(await _db(), me, jid)


@router.post("/jobs/{jid}/deliver")
async def deliver(jid: str, body: DeliverIn, me: str = Depends(get_current_active_user)):
    return await svc.deliver(await _db(), me, jid, body.video_id)


@router.post("/jobs/{jid}/done")
async def done(jid: str, body: DoneIn, me: str = Depends(get_current_active_user)):
    return await svc.done(await _db(), me, jid, body.good, body.on_time)


@router.post("/jobs/{jid}/rate")
async def rate(jid: str, body: RateIn, me: str = Depends(get_current_active_user)):
    return await svc.rate_poster(await _db(), me, jid, body.good)


@router.post("/jobs/{jid}/report")
async def report(jid: str, body: ReportIn, me: str = Depends(get_current_active_user)):
    return await svc.report(await _db(), me, jid, body.reason)


@router.get("/people/{uid}")
async def person(uid: str, me: str = Depends(get_current_active_user)):
    return await svc.person(await _db(), uid)


@router.get("/ready")
async def ready(me: str = Depends(get_current_active_user)):
    return await svc.ready_status(await _db(), me)


@router.post("/ready/reel")
async def send_reel(body: ReelIn, me: str = Depends(get_current_active_user)):
    return await svc.send_reel(await _db(), me, body.video_ids)


@router.get("/admin/reels")
async def admin_reels(admin=Depends(require_admin)):
    return await svc.admin_reels(get_database())


@router.post("/admin/reels/{uid}")
async def admin_decide_reel(uid: str, body: ReelDecideIn, admin=Depends(require_admin)):
    return await svc.admin_decide_reel(get_database(), str(admin), uid, body.action, body.reasons)


@router.get("/admin/rules")
async def admin_rules(admin=Depends(require_admin)):
    return await svc.rules(get_database())


@router.put("/admin/rules")
async def admin_set_rules(body: Dict[str, Any], admin=Depends(require_admin)):
    return await svc.set_rules(get_database(), body)


@router.get("/admin/readout")
async def admin_readout(admin=Depends(require_admin)):
    return await svc.readout(get_database())


@router.get("/admin/jobs")
async def admin_jobs(admin=Depends(require_admin)):
    return await svc.admin_view(get_database())


@router.post("/admin/jobs/{jid}")
async def admin_decide(jid: str, body: DecideIn, admin=Depends(require_admin)):
    return await svc.admin_decide(get_database(), jid, body.action)
