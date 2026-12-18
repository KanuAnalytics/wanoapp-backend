"""Community groups (app/services/groups.py). Behind "groups", OFF until the
lawyer's review; while off every route is 404 (Admin works)."""

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from app.api.deps import get_current_active_user, require_admin
from app.core.database import get_database
from app.services import groups as svc
from app.services import groups_plus as plus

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
    # 2.3.77 (groups_plus)
    slow_seconds: Optional[Literal[0, 30, 300, 3600]] = Field(None, description="Slow mode (2.3.77): seconds between a member's messages")
    rules: Optional[List[StrictStr]] = Field(None, max_length=3, description="Hello card rules (2.3.77), up to 3")


class JoinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Optional[StrictStr] = Field(None, max_length=20)


class PollIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: StrictStr = Field(max_length=400)
    options: List[StrictStr] = Field(min_length=2, max_length=4)
    days: Literal[1, 7] = 1


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: StrictStr = Field(max_length=200)
    starts_at: StrictStr = Field(max_length=40)
    place: Optional[StrictStr] = Field(None, max_length=240)
    link: Optional[StrictStr] = Field(None, max_length=300)


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Optional[StrictStr] = Field(None, max_length=4000)
    post_id: Optional[StrictStr] = Field(None, max_length=40)
    client_id: Optional[StrictStr] = Field(None, max_length=64)
    reply_to: Optional[StrictStr] = Field(None, max_length=40)
    poll: Optional[PollIn] = None
    event: Optional[EventIn] = None


class ManageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "decline", "remove", "ban", "admin", "unadmin", "mute", "unmute"]


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: Optional[StrictStr] = Field(None, max_length=40)
    user_id: Optional[StrictStr] = Field(None, max_length=40)
    reason: Literal["scam", "spam", "harassment", "hate", "nudity", "violence", "child_safety", "under_18", "private_photo", "other"]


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


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["removed", "kept"]
    note: Optional[StrictStr] = Field(None, max_length=300)


class CountryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cc: StrictStr = Field(min_length=2, max_length=2)
    also: List[StrictStr] = Field(default_factory=list, max_length=20)
    name: StrictStr = Field(max_length=120)
    about: StrictStr = Field(max_length=1000)
    welcome: StrictStr = Field(max_length=4000)
    photo: Optional[StrictStr] = Field(None, max_length=2048)


class ServesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    countries: List[StrictStr] = Field(max_length=30)


@router.post("/admin/reports/{rid}")
async def admin_answer(rid: str, body: AnswerIn, admin: str = Depends(require_admin)):
    """Answer a group report: the reporter sees "We removed it" or "We looked and kept it"."""
    return await plus.answer(get_database(), admin, rid, body.outcome, body.note)


@router.get("/admin/countries")
async def admin_countries(minimum: int = Query(plus.COUNTRY_MIN, ge=1, le=100000), _: str = Depends(require_admin)):
    """Country groups (Dec 2026): countries with Wano accounts, which group serves each, and the language templates."""
    return await plus.countries(get_database(), minimum)


@router.post("/admin/countries", status_code=201)
async def admin_make_country(body: CountryIn, admin: str = Depends(require_admin)):
    """Make a country's Wano group from Admin, no build needed: run by @WanoTeam, verified, welcome pinned."""
    from app.services import admin_log
    db = get_database()
    out = await plus.make_country(db, admin, cc=body.cc, name=body.name, about=body.about, welcome=body.welcome,
                                  photo=body.photo, extra=body.also)
    await admin_log.record(db, admin, "group_country", {"name": out["name"], "countries": out["countries"]})
    return out


@router.put("/admin/countries/{gid}")
async def admin_serves(gid: str, body: ServesIn, _: str = Depends(require_admin)):
    """Which countries one of Wano's groups serves (who sees it under Near you)."""
    return await plus.set_countries(get_database(), gid, body.countries)


@router.post("/admin/{gid}/post", status_code=201)
async def admin_post(gid: str, text: Optional[str] = Form(None, min_length=2, max_length=2000),
                     files: List[UploadFile] = File(default=[]), client_id: Optional[str] = Form(None, max_length=64),
                     photo_urls: List[str] = Form(default=[]), post_id: Optional[str] = Form(None, max_length=40),
                     admin: str = Depends(require_admin)):
    """Post in one of Wano's own groups as @WanoTeam (its official owner): text, plus up to 2 photos
    (uploaded, or links to Wano's stock-photo library's download server)."""
    from app.services import admin_log
    from app.api.v1.messages import _read_files
    db = get_database()
    files = [f for f in (files or []) if getattr(f, "filename", None)]
    photo_urls = [u for u in (photo_urls or []) if u]
    if len(files) + len(photo_urls) > 2:
        raise HTTPException(status_code=422, detail="Up to 2 photos")
    data = await _read_files(files) if files else []
    for u in photo_urls:
        data.append((await plus.stock_photo(u), "photo"))
    if not text and not post_id:
        raise HTTPException(status_code=422, detail="Add a message")
    out = await plus.post_as_team(db, gid, text, data, client_id, post_id=post_id)
    await admin_log.record(db, admin, "group_team_post", {"group": gid, "photos": len(data), "video": post_id})
    return out


class TeamEditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    about: Optional[StrictStr] = Field(None, max_length=1000)
    rules: Optional[List[StrictStr]] = Field(None, max_length=10)


@router.patch("/admin/{gid}/team")
async def admin_team_edit(gid: str, body: TeamEditIn, admin: str = Depends(require_admin)):
    """A Wano group's description and rules, set as @WanoTeam (groups run by @WanoTeam or Wano staff)."""
    from app.services import admin_log
    db = get_database()
    out = await plus.edit_as_team(db, gid, **body.model_dump())
    await admin_log.record(db, admin, "group_team_edit", {"group": gid})
    return out


@router.post("/admin/{gid}")
async def admin_action(gid: str, body: AdminIn, _: str = Depends(require_admin)):
    return await svc.admin_action(get_database(), gid, body.action)


@router.get("/reports/mine")
async def my_reports(me: str = Depends(get_current_active_user)):
    """2.3.77: my group reports and Wano's answer to each."""
    return await plus.mine(await _db(me), me)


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
    return await svc.send(await _db(me), me, gid, text=body.text, post_id=body.post_id, client_id=body.client_id,
                          reply_to=body.reply_to, poll=body.poll.model_dump() if body.poll else None,
                          event=body.event.model_dump() if body.event else None)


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
    return await svc.report(await _db(me), me, gid, body.message_id, body.reason, body.user_id)


class ReactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emoji: Optional[StrictStr] = Field(None, max_length=16)


class VoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    option: Optional[int] = Field(None, ge=0, le=3)


class PinIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: Optional[StrictStr] = Field(None, max_length=40)


class ApproveAllIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    only_following: StrictBool = False


@router.post("/{gid}/hello")
async def hello(gid: str, me: str = Depends(get_current_active_user)):
    """2.3.77: the new member read the group's Hello card."""
    return await plus.hello(await _db(me), me, gid)


@router.post("/{gid}/approve-all")
async def approve_all(gid: str, body: ApproveAllIn, me: str = Depends(get_current_active_user)):
    return await plus.approve_all(await _db(me), me, gid, body.only_following)


@router.put("/{gid}/messages/{mid}/react")
async def react(gid: str, mid: str, body: ReactIn, me: str = Depends(get_current_active_user)):
    return await plus.react(await _db(me), me, gid, mid, body.emoji)


@router.put("/{gid}/messages/{mid}/vote")
async def vote(gid: str, mid: str, body: VoteIn, me: str = Depends(get_current_active_user)):
    return await plus.vote(await _db(me), me, gid, mid, body.option)


@router.put("/{gid}/pin")
async def pin(gid: str, body: PinIn, me: str = Depends(get_current_active_user)):
    return await plus.pin(await _db(me), me, gid, body.message_id)


@router.get("/{gid}/today")
async def today(gid: str, me: str = Depends(get_current_active_user)):
    """2.3.77: what's new since I last looked, and the 3 posts people liked most."""
    return await plus.today(await _db(me), me, gid)


@router.put("/{gid}/notify")
async def notify(gid: str, body: NotifyIn, me: str = Depends(get_current_active_user)):
    return await svc.notify(await _db(me), me, gid, body.level)


# ------------------------------------------------------------------ 2.3.78
class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: StrictStr = Field(max_length=4000)


class ForwardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_groups: List[StrictStr] = Field(default_factory=list, max_length=5)
    to_chats: List[StrictStr] = Field(default_factory=list, max_length=5)


class FlagIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    not_confirmed: StrictBool


class GoingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    going: StrictBool


@router.post("/{gid}/media", status_code=201, description="Photos or a video in a group (2.3.78, chat_media)")
async def send_media(gid: str, files: List[UploadFile] = File(...), caption: Optional[str] = Form(None, max_length=2000),
                     client_id: Optional[str] = Form(None, max_length=64), reply_to: Optional[str] = Form(None, max_length=40),
                     me: str = Depends(get_current_active_user)):
    from app.api.v1.messages import _read_files
    db = await _db(me)
    return await svc.send_media(db, me, gid, await _read_files(files), caption, client_id, reply_to)


@router.patch("/{gid}/messages/{mid}")
async def edit_message(gid: str, mid: str, body: EditIn, me: str = Depends(get_current_active_user)):
    return await plus.edit(await _db(me), me, gid, mid, body.text)


@router.post("/{gid}/messages/{mid}/forward")
async def forward(gid: str, mid: str, body: ForwardIn, me: str = Depends(get_current_active_user)):
    return await plus.forward(await _db(me), me, gid, mid, body.to_groups, body.to_chats)


@router.put("/{gid}/messages/{mid}/flag")
async def flag(gid: str, mid: str, body: FlagIn, me: str = Depends(get_current_active_user)):
    return await plus.flag(await _db(me), me, gid, mid, body.not_confirmed)


@router.put("/{gid}/messages/{mid}/going")
async def going(gid: str, mid: str, body: GoingIn, me: str = Depends(get_current_active_user)):
    return await plus.going(await _db(me), me, gid, mid, body.going)


@router.get("/{gid}/media")
async def media(gid: str, before: Optional[str] = Query(None, max_length=40), me: str = Depends(get_current_active_user)):
    return await plus.media_page(await _db(me), me, gid, before)


@router.get("/{gid}/preview")
async def preview(gid: str, me: str = Depends(get_current_active_user)):
    """2.3.78 ("groups_polish"): the Wano videos lately shared in a group, shown before joining."""
    return await plus.preview(await _db(me), me, gid)


@router.get("/{gid}/search")
async def search(gid: str, q: str = Query("", max_length=60), me: str = Depends(get_current_active_user)):
    return await plus.search(await _db(me), me, gid, q)


@router.get("/{gid}/card")
async def card(gid: str, me: str = Depends(get_current_active_user)):
    """2.3.78: the admins' week in this group."""
    return await plus.card(await _db(me), me, gid)
