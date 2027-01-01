"""Admin > Wano TV titles and Wano TV numbers (see app/services/tv_admin.py)."""

from typing import Optional, Union

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from app.api.deps import require_admin
from app.core.database import get_database
from app.services import admin_log, tv_admin, tv_more, tv_strip

router = APIRouter()
EP = Query(None, pattern=r"^s\d{1,3}e\d{1,4}$")


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(..., max_length=20)


class FileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field("", max_length=200)
    size: int = Field(0, ge=0)


class CaptionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: str = Field(..., min_length=2, max_length=12)
    label: str = Field("", max_length=40)
    text: str = Field(..., min_length=1, max_length=2_000_000)


class ClipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video: str = Field(..., min_length=1, max_length=300)


class RulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after_portion: Optional[Union[StrictFloat, StrictInt]] = None
    min_posts: Optional[StrictInt] = None
    gap_posts: Optional[StrictInt] = None
    max_per_session: Optional[StrictInt] = None
    show_seconds: Optional[StrictInt] = None
    closes_per_week: Optional[StrictInt] = None


def _bg(tasks: BackgroundTasks):
    return lambda fn, *a: tasks.add_task(fn, *a)


@router.get("/titles")
async def titles(admin: str = Depends(require_admin)):
    return await tv_admin.list_titles(get_database())


@router.post("/titles", status_code=201)
async def create(body: tv_admin.TitleIn, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.create_title(db, body)
    await admin_log.record(db, admin, "tv_title_created", {"title": out["id"], "slug": body.slug})
    return out


@router.get("/titles/{title_id}")
async def one(title_id: str, admin: str = Depends(require_admin)):
    return await tv_admin.get_title(get_database(), title_id)


@router.put("/titles/{title_id}")
async def update(title_id: str, body: tv_admin.TitleIn, admin: str = Depends(require_admin)):
    db = get_database()
    before = await db.tv_titles.find_one({"_id": tv_admin._oid(title_id)}, {"owner_email": 1}) or {}
    out = await tv_admin.update_title(db, title_id, body)
    await admin_log.record(db, admin, "tv_title_edited", {"title": title_id})
    if (before.get("owner_email") or "") != (out.get("owner_email") or ""):
        await admin_log.record(db, admin, "tv_owner_set", {"title": title_id, "from": before.get("owner_email") or "",
                                                           "to": out.get("owner_email") or ""})
    return out


@router.post("/titles/{title_id}/status")
async def set_status(title_id: str, body: StatusIn, tasks: BackgroundTasks, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.set_status(db, title_id, body.status, _bg(tasks))
    await admin_log.record(db, admin, "tv_title_status", {"title": title_id, "status": body.status})
    return out


@router.post("/titles/{title_id}/notify")
async def notify(title_id: str, tasks: BackgroundTasks, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.notify_everyone(db, title_id, _bg(tasks))
    await admin_log.record(db, admin, "tv_title_notified", {"title": title_id})
    return out


@router.put("/titles/{title_id}/episodes")
async def save_episode(title_id: str, body: tv_admin.EpisodeIn, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.save_episode(db, title_id, body)
    await admin_log.record(db, admin, "tv_episode_saved", {"title": title_id, "episode": f"s{body.season}e{body.number}"})
    return out


@router.delete("/titles/{title_id}/episodes/{ep_id}")
async def delete_episode(title_id: str, ep_id: str, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.delete_episode(db, title_id, ep_id[:12])
    await admin_log.record(db, admin, "tv_episode_removed", {"title": title_id, "episode": ep_id[:12]})
    return out


@router.post("/titles/{title_id}/art-file")
async def art_file(title_id: str, file: UploadFile = File(...), admin: str = Depends(require_admin)):
    """A poster or picture, sent through the server (no storage settings needed in the browser)."""
    from app.services import tv_files
    data = await file.read(tv_files.MAX_ART_BYTES + 1)
    return await tv_admin.art_save(get_database(), title_id, file.filename or "", data)


@router.post("/titles/{title_id}/film")
async def film(title_id: str, body: FileIn, episode: Optional[str] = EP, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.film_upload(db, title_id, episode, body.filename, body.size)
    await admin_log.record(db, admin, "tv_film_upload", {"title": title_id, "episode": episode, "uid": out["uid"]})
    return out


@router.post("/titles/{title_id}/trailer")
async def trailer(title_id: str, body: FileIn, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.trailer_upload(db, title_id, body.filename, body.size)
    await admin_log.record(db, admin, "tv_trailer_upload", {"title": title_id, "uid": out["uid"]})
    return out


@router.post("/titles/{title_id}/trailer/check")
async def trailer_check(title_id: str, admin: str = Depends(require_admin)):
    return await tv_admin.check_trailer(get_database(), title_id)


@router.post("/titles/{title_id}/film/check")
async def film_check(title_id: str, episode: Optional[str] = EP, admin: str = Depends(require_admin)):
    return await tv_admin.check_film(get_database(), title_id, episode)


@router.post("/titles/{title_id}/offline")
async def offline(title_id: str, body: FileIn, episode: Optional[str] = EP, admin: str = Depends(require_admin)):
    return await tv_admin.offline_copy(get_database(), title_id, episode, body.filename, body.size)


@router.post("/titles/{title_id}/captions")
async def captions(title_id: str, body: CaptionsIn, episode: Optional[str] = EP, admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.add_captions(db, title_id, episode, body.language, body.label, body.text)
    await admin_log.record(db, admin, "tv_captions_added", {"title": title_id, "episode": episode,
                                                             "language": body.language})
    return out


@router.delete("/titles/{title_id}/captions/{language}")
async def captions_remove(title_id: str, language: str, episode: Optional[str] = EP,
                          admin: str = Depends(require_admin)):
    db = get_database()
    out = await tv_admin.remove_captions(db, title_id, episode, language[:12])
    await admin_log.record(db, admin, "tv_captions_removed", {"title": title_id, "language": language[:12]})
    return out


def _video_id(text: str) -> str:
    import re
    m = re.search(r"([0-9a-fA-F]{24})", text or "")
    if not m:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Paste a post link or ID")
    return m.group(1).lower()


@router.post("/titles/{title_id}/clips")
async def add_clip(title_id: str, body: ClipIn, admin: str = Depends(require_admin)):
    db = get_database()
    vid = _video_id(body.video)
    out = await tv_more.link_clip(db, vid, title_id)
    await admin_log.record(db, admin, "tv_clip_linked", {"title": title_id, "video": vid})
    return out


@router.delete("/clips/{video_id}")
async def remove_clip(video_id: str, admin: str = Depends(require_admin)):
    db = get_database()
    vid = _video_id(video_id)
    out = await tv_more.link_clip(db, vid, None)
    await admin_log.record(db, admin, "tv_clip_unlinked", {"video": vid})
    return out


@router.get("/stats")
async def stats(days: int = Query(30, ge=1, le=60), admin: str = Depends(require_admin)):
    return await tv_admin.stats(get_database(), days)


@router.get("/strip-rules")
async def strip_rules(admin: str = Depends(require_admin)):
    return {"rules": await tv_strip.rules(get_database()), "bounds": tv_strip.RULE_BOUNDS}


@router.post("/strip-rules")
async def set_strip_rules(body: RulesIn, admin: str = Depends(require_admin)):
    db = get_database()
    try:
        out = await tv_strip.set_rules(db, body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    await admin_log.record(db, admin, "tv_strip_rules", body.model_dump(exclude_none=True))
    return {"rules": out}


@router.get("/playback-stats")
async def playback_stats(days: int = Query(30, ge=1, le=90), admin: str = Depends(require_admin)):
    from app.services import tv_analytics
    rows = await tv_analytics.report(get_database(), days)
    return {"days": days, "items": [{"title_id": str(r["_id"]["title_id"]), "episode": r["_id"].get("episode"),
            "trailer": bool(r["_id"].get("trailer")), "starts": r["starts"], "completed": r["completed"],
            "errors": r["errors"], "stopped_quarters": [r["stopped_under_25"], r["stopped_25_50"], r["stopped_50_75"], r["stopped_75_100"]],
            "avg_pct": round(r["avg_pct"] * 100) if r.get("avg_pct") is not None else None} for r in rows],
            "recent_errors": await tv_analytics.recent_errors(get_database(), days)}


# ---------------------------------------------------------------- 2.3.63

class PartIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    start: float = Field(..., ge=0, le=43200)
    end: float = Field(..., ge=0, le=43200)
    title: str = Field("", max_length=80)


class PartsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parts: list[PartIn] = Field(default_factory=list, max_length=30)


@router.post("/titles/{title_id}/parts/propose")
async def parts_propose(title_id: str, admin: str = Depends(require_admin)):
    """tv_parts: look for good places to cut the film into episodes (background)."""
    from app.services import tv_parts
    return await tv_parts.start(get_database(), title_id[:40])


@router.get("/titles/{title_id}/parts")
async def parts_get(title_id: str, admin: str = Depends(require_admin)):
    from app.services import tv_parts
    return await tv_parts.proposal(get_database(), title_id[:40])


@router.put("/titles/{title_id}/parts")
async def parts_save(title_id: str, body: PartsIn, admin: str = Depends(require_admin)):
    """Save (approve) the film's episodes; an empty list removes them."""
    from app.services import tv_parts
    db = get_database()
    out = await tv_parts.save(db, title_id[:40], [p.model_dump() for p in body.parts])
    await admin_log.record(db, admin, "tv_parts", {"title": title_id[:40], "parts": len(out["parts"])})
    return out


class StoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: Optional[str] = Field(None, max_length=40)
    winner_video_id: Optional[str] = Field(None, max_length=40)
    winner_name: Optional[str] = Field(None, max_length=60)


@router.put("/titles/{title_id}/story")
async def story_set(title_id: str, body: StoryIn, admin: str = Depends(require_admin)):
    """tv_story: Finish the Story. Link a challenge (the fans' next episode), and
    later the winning post. No challenge: removed."""
    from bson import ObjectId
    db = get_database()
    if not ObjectId.is_valid(title_id[:40]):
        raise HTTPException(400, "Invalid title ID")
    doc = await db.tv_titles.find_one({"_id": ObjectId(title_id[:40])}, {"_id": 1})
    if not doc:
        raise HTTPException(404, "Title not found")
    if not body.challenge_id:
        await db.tv_titles.update_one({"_id": doc["_id"]}, {"$unset": {"story": ""}})
        return {"story": None}
    if not ObjectId.is_valid(body.challenge_id) or not await db.challenges.find_one({"_id": ObjectId(body.challenge_id)}, {"_id": 1}):
        raise HTTPException(404, "Challenge not found")
    story = {"challenge_id": body.challenge_id}
    if body.winner_video_id:
        v = await db.videos.find_one({"_id": ObjectId(body.winner_video_id)} if ObjectId.is_valid(body.winner_video_id) else {"_id": None},
                                     {"creator_id": 1, "is_active": 1})
        if not v or v.get("is_active") is False:
            raise HTTPException(404, "Winning post not found")
        from app.services import home_ground
        creator = await db.users.find_one({"_id": v.get("creator_id")}, {"date_of_birth": 1, "display_name": 1, "username": 1})
        # Public pages never show an under-18's work: the winner must be an adult.
        if not creator or home_ground.age_of((creator or {}).get("date_of_birth")) is None \
                or home_ground.age_of(creator.get("date_of_birth")) < 18:
            raise HTTPException(400, "The winner must be 18 or over (with a birthday on their account)")
        story.update({"winner_video_id": body.winner_video_id,
                      "winner_name": (body.winner_name or creator.get("display_name") or creator.get("username") or "")[:60]})
    await db.tv_titles.update_one({"_id": doc["_id"]}, {"$set": {"story": story}})
    await admin_log.record(db, admin, "tv_story", {"title": title_id[:40], **story})
    tv_more.clear_cache()
    return {"story": story}


# ---------------------------------------------------------------- monthly reports to owners (Dec 2026)

class OwnerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_email: str = Field(..., min_length=5, max_length=200)
    owner_name: str = Field("", max_length=120)


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    month: str = Field("", max_length=7)
    to: str = Field("", max_length=200)


def _month(m: str) -> str:
    from datetime import datetime
    from app.services import tv_reports
    m = m or tv_reports.previous_month(datetime.utcnow())
    try:
        tv_reports.month_of(m)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    return m


@router.get("/reports")
async def reports(admin: str = Depends(require_admin)):
    """Every title, its owner email (who gets the monthly report) and its last report."""
    from app.services import tv_reports
    return await tv_reports.owners(get_database())


@router.put("/titles/{title_id}/owner")
async def set_owner(title_id: str, body: OwnerIn, admin: str = Depends(require_admin)):
    """Set who gets this title's monthly report. Works on live titles too, without the full form."""
    from datetime import datetime
    db = get_database()
    email = tv_admin.clean_email(body.owner_email)
    if not email:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The owner's email doesn't look right")
    doc = await tv_admin._get(db, title_id)
    await db.tv_titles.update_one({"_id": doc["_id"]}, {"$set": {
        "owner_email": email, "owner_name": body.owner_name.strip()[:120], "owner_source": "team",
        "owner_set_at": datetime.utcnow(), "owner_set_by": admin}})
    await admin_log.record(db, admin, "tv_owner_set", {"title": title_id, "from": doc.get("owner_email") or "", "to": email})
    return await tv_admin.get_title(db, title_id)


@router.post("/reports/autofill")
async def autofill(admin: str = Depends(require_admin)):
    """Fill missing owner emails from the filmmakers' submissions (never overwrites one the team typed)."""
    from app.services import tv_reports
    db = get_database()
    n = await tv_reports.autofill_owners(db)
    await admin_log.record(db, admin, "tv_owner_autofill", {"filled": n})
    return {"filled": n, **(await tv_reports.owners(db))}


@router.post("/titles/{title_id}/report/preview")
async def report_preview(title_id: str, body: ReportIn, admin: str = Depends(require_admin)):
    """The report as the owner would get it, for a month (default: last month). Sends nothing."""
    from app.services import tv_reports
    db = get_database()
    doc = await tv_admin._get(db, title_id)
    rep = await tv_reports.build(db, doc, _month(body.month))
    subject, text, html = tv_reports.render(rep, doc.get("owner_name") or "")
    return {"subject": subject, "text": text, "html": html, "report": rep, "to": doc.get("owner_email") or ""}


@router.post("/titles/{title_id}/report/test")
async def report_test(title_id: str, body: ReportIn, admin: str = Depends(require_admin)):
    """Send this title's report to the given email (yours), marked [Test]. The owner gets nothing."""
    from app.services import tv_reports
    db = get_database()
    doc = await tv_admin._get(db, title_id)
    out = await tv_reports.send_one(db, doc, _month(body.month), to=body.to, test=True)
    await admin_log.record(db, admin, "tv_report_test", {"title": title_id, "to": out.get("to")})
    out.pop("report", None)
    return out


@router.post("/reports/send-now")
async def reports_send_now(admin: str = Depends(require_admin)):
    """Send last month's reports now to every owner who hasn't had theirs (switch must be on).
    Safe to press twice: each title gets one report per month."""
    from app.services import tv_reports
    db = get_database()
    if not await tv_reports.on(db):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Turn on the tv_monthly_reports switch first")
    out = await tv_reports.run(db, force=True)
    await admin_log.record(db, admin, "tv_reports_sent", out)
    return out
