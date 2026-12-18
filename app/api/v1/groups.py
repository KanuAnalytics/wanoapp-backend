"""Community groups (app/services/groups.py). Behind "groups", OFF until the
lawyer's review; while off every route is 404 (Admin works)."""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from app.api.deps import get_current_active_user, require_admin
from app.core.database import get_database
from app.services import groups as svc

router = APIRouter()


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(max_length=120)
    about: Optional[StrictStr] = Field(None, max_length=1000)
    topic: Literal[svc.TOPICS] = "other"  # type: ignore[valid-type]
    place_id: Optional[StrictStr] = Field(None, max_length=80)
    join_mode: Literal["open", "approve"] = "approve"
    listed: StrictBool = True


class UpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[StrictStr] = Field(None, max_length=120)
    about: Optional[StrictStr] = Field(None, max_length=1000)
    join_mode: Optional[Literal["open", "approve"]] = None
    admins_only_post: Optional[StrictBool] = None
    links_off: Optional[StrictBool] = None
    listed: Optional[StrictBool] = None
    invite_on: Optional[StrictBool] = None
    new_invite: Optional[StrictBool] = None
    link_direct: Optional[StrictBool] = None
    # 2.3.76: a picture uploaded from the app (Wano's own storage only); "" removes it
    photo: Optional[StrictStr] = Field(None, max_length=2048, description="Group photo (2.3.76): a Wano upload URL, or \"\" to remove")


class JoinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Optional[StrictStr] = Field(None, max_length=20)


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Optional[StrictStr] = Field(None, max_length=4000)
    post_id: Optional[StrictStr] = Field(None, max_length=40)
    client_id: Optional[StrictStr] = Field(None, max_length=64)


class ManageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "remove", "ban", "admin", "unadmin", "mute", "unmute"]


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: Optional[StrictStr] = Field(None, max_length=40)
    reason: Literal["scam", "spam", "harassment", "hate", "nudity", "violence", "child_safety", "other"]


class NotifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Literal["all", "mentions", "none"]


class AdminIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["verify", "unverify", "hide", "restore"]


async def _db(me: Optional[str] = None):
    db = get_database()
    await svc.require(db, me)
    return db


@router.post("", status_code=201)
async def create(body: CreateIn, me: str = Depends(get_current_active_user)):
    return await svc.create(await _db(me), me, **body.model_dump())


@router.get("")
async def directory(q: str = Query("", max_length=40), place_id: Optional[str] = Query(None, max_length=80),
                    topic: Optional[str] = Query(None, max_length=20), me: str = Depends(get_current_active_user)):
    return await svc.directory(await _db(me), me, q, place_id, topic)


@router.get("/mine")
async def mine(me: str = Depends(get_current_active_user)):
    return await svc.mine(await _db(me), me)


class AddSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    who_can_add: Literal["following", "anyone", "nobody"]


class AddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: StrictStr = Field(max_length=40)


@router.get("/settings")
async def add_settings(me: str = Depends(get_current_active_user)):
    """Who may add me to a group directly."""
    return await svc.add_settings(await _db(me), me)


@router.put("/settings")
async def set_add_settings(body: AddSettingsIn, me: str = Depends(get_current_active_user)):
    return await svc.add_settings(await _db(me), me, body.who_can_add)


@router.post("/{gid}/add")
async def add_member(gid: str, body: AddIn, me: str = Depends(get_current_active_user)):
    """A group admin adds someone directly (only if that person allows it)."""
    return await svc.add_member(await _db(me), me, gid, body.user_id)


@router.post("/join")
async def join_by_code(body: JoinIn, me: str = Depends(get_current_active_user)):
    if not body.code:
        raise HTTPException(status_code=422, detail="Send the invite code")
    return await svc.join(await _db(me), me, code=body.code)


@router.get("/admin")
async def admin_view(_: str = Depends(require_admin)):
    return await svc.admin_view(get_database())


@router.get("/admin/list")
async def admin_list(_: str = Depends(require_admin)):
    """Every group (Wano's starter groups first) with size, verified and link."""
    return {"groups": await svc.admin_list(get_database())}


@router.post("/admin/starters")
async def admin_starters(admin: str = Depends(require_admin)):
    """Make Wano's 12 starter groups (works while the groups switch is off; safe to repeat)."""
    from app.services import admin_log
    db = get_database()
    out = await svc.starters(db, admin)
    await admin_log.record(db, admin, "group_starters", {"made": out["made"]})
    return out


@router.post("/admin/{gid}")
async def admin_action(gid: str, body: AdminIn, _: str = Depends(require_admin)):
    return await svc.admin_action(get_database(), gid, body.action)


@router.get("/near")
async def near(me: str = Depends(get_current_active_user)):
    """2.3.76: groups for your area, your country's Wano group, and Wano's groups for everyone."""
    return await svc.near(await _db(me), me)


@router.get("/for-video/{vid}")
async def for_video(vid: str, me: str = Depends(get_current_active_user)):
    """2.3.76: the group a video's creator shared it in, if it's listed."""
    return await svc.for_video(await _db(me), me, vid)


@router.get("/{gid}")
async def get(gid: str, me: str = Depends(get_current_active_user)):
    return await svc.get(await _db(me), me, gid)


@router.patch("/{gid}")
async def update(gid: str, body: UpdateIn, me: str = Depends(get_current_active_user)):
    return await svc.update(await _db(me), me, gid, **body.model_dump())


@router.post("/{gid}/join")
async def join(gid: str, me: str = Depends(get_current_active_user)):
    return await svc.join(await _db(me), me, gid=gid)


@router.post("/{gid}/leave")
async def leave(gid: str, me: str = Depends(get_current_active_user)):
    return await svc.leave(await _db(me), me, gid)


@router.get("/{gid}/members")
async def members(gid: str, state: Literal["member", "pending"] = "member", me: str = Depends(get_current_active_user)):
    return await svc.members(await _db(me), me, gid, state)


@router.post("/{gid}/members/{uid}")
async def manage(gid: str, uid: str, body: ManageIn, me: str = Depends(get_current_active_user)):
    return await svc.manage(await _db(me), me, gid, uid, body.action)


@router.get("/{gid}/messages")
async def page(gid: str, before: Optional[str] = Query(None, max_length=40), limit: int = Query(40, ge=1, le=100),
               me: str = Depends(get_current_active_user)):
    return await svc.page(await _db(me), me, gid, before, limit)


@router.post("/{gid}/messages", status_code=201)
async def send(gid: str, body: SendIn, me: str = Depends(get_current_active_user)):
    return await svc.send(await _db(me), me, gid, text=body.text, post_id=body.post_id, client_id=body.client_id)


@router.post("/{gid}/voice", status_code=201)
async def voice(gid: str, file: UploadFile = File(...), duration_ms: int = Form(...),
                client_id: Optional[str] = Form(None, max_length=64), me: str = Depends(get_current_active_user)):
    db = await _db(me)
    from app.services import messages as dm
    data = await file.read(dm.VOICE_MAX_BYTES + 1)
    return await svc.send_voice(db, me, gid, data, duration_ms, client_id)


@router.delete("/{gid}/messages/{mid}")
async def delete_message(gid: str, mid: str, me: str = Depends(get_current_active_user)):
    return await svc.delete_message(await _db(me), me, gid, mid)


@router.post("/{gid}/report")
async def report(gid: str, body: ReportIn, me: str = Depends(get_current_active_user)):
    return await svc.report(await _db(me), me, gid, body.message_id, body.reason)


@router.put("/{gid}/notify")
async def notify(gid: str, body: NotifyIn, me: str = Depends(get_current_active_user)):
    return await svc.notify(await _db(me), me, gid, body.level)
