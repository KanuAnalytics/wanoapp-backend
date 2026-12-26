"""Weekly challenges (see app/services/challenges.py)."""

import re
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.deps import get_optional_active_user, require_admin
from app.services import guest_safe as _guest_safe
from app.core.database import get_database
from app.services import admin_log
from app.services import challenges as svc

router = APIRouter()


class ChallengeIn(BaseModel):
    hashtag: str
    title: str = Field(..., min_length=2, max_length=80)
    description: str = Field("", max_length=500)
    starts_at: datetime
    ends_at: datetime
    prize_points: int = Field(0, ge=0, le=100_000)

    @field_validator("hashtag")
    @classmethod
    def _tag(cls, v):
        m = svc.HASHTAG.match(v.strip())
        if not m:
            raise ValueError("hashtag: 2-40 letters, numbers or _")
        return m.group(1).lower()

    @model_validator(mode="after")
    def _window(self):
        start, end = svc._naive(self.starts_at), svc._naive(self.ends_at)
        if end <= start or end <= svc._naive(svc._utcnow()):
            raise ValueError("ends_at must be after starts_at and in the future")
        if end - start > timedelta(days=svc.MAX_DAYS):
            raise ValueError(f"at most {svc.MAX_DAYS} days")
        return self


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(body: ChallengeIn, admin: str = Depends(require_admin)):
    db = get_database()
    doc = {"hashtag": body.hashtag, "title": body.title.strip(), "description": body.description.strip(),
           "starts_at": svc._naive(body.starts_at), "ends_at": svc._naive(body.ends_at),
           "prize_points": body.prize_points, "created_by": ObjectId(admin), "created_at": datetime.utcnow()}
    from app.services import challenge_fair
    if await challenge_fair.on(db):
        doc["rules"] = challenge_fair.RULES     # fair scoring for its whole life
    doc["_id"] = (await db.challenges.insert_one(doc)).inserted_id
    await admin_log.record(db, admin, "challenge_create", {"id": str(doc["_id"]), "hashtag": doc["hashtag"]})
    return svc.public(doc, svc._utcnow())


@router.get("")
async def list_challenges(current_user: Optional[str] = Depends(get_optional_active_user)):
    """Live, upcoming, and ended in the last 14 days. Logged out: authenticated=false."""
    db = get_database()
    now = svc._utcnow()
    docs = await db.challenges.find({"ends_at": {"$gte": svc._naive(now) - timedelta(days=14)}}).to_list(200)
    # One ended early within its first hour was a test or a mistake: not shown.
    docs = [d for d in docs if not (d.get("ended_early_by") and d["ends_at"] - d["starts_at"] < timedelta(hours=1))]
    order = {"live": 0, "upcoming": 1, "ended": 2}
    from app.services import creator_push
    if await creator_push.on(db, svc.SPONSOR_SWITCH):
        viewer = await db.users.find_one({"_id": ObjectId(current_user)},
                                         {"localization": 1, "date_of_birth": 1}) if current_user else None
        docs = [d for d in docs if svc.sponsor_visible(d, viewer)]
        out = [svc.with_sponsor(svc.public(d, now), d) for d in docs]
    else:
        out = [svc.public(d, now) for d in docs]
    out.sort(key=lambda c: (order[c["state"]], c["ends_at"]))
    # challenge_live (app 2.3.82): joined count, faces and a video for the live and recent ones.
    from app.services import creator_push as _cp
    if await _cp.on(db, svc.LIVE_SWITCH):
        by_id = {str(d["_id"]): d for d in docs}
        for c in [c for c in out if c["state"] != "upcoming"][:6]:
            c.update(await svc.live_info(db, by_id[c["id"]]))
    return out


@router.get("/feed-card")
@_guest_safe.adults_only_for_guests
async def feed_card(tab: str = Query(..., max_length=20), page: int = Query(1, ge=1, le=10_000),
                    ids: Optional[str] = Query(None, max_length=1200),
                    kinds: Optional[str] = Query(None, max_length=60),
                    current_user: Optional[str] = Depends(get_optional_active_user),
                    x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    """feed_challenge (app 2.3.83): a live challenge to show between posts on this
    page, or {"card": null}. See app/services/challenge_card.py."""
    from app.services import challenge_card, creator_push as _cp
    db = get_database()
    await _cp.require(db, challenge_card.SWITCH)
    if not await _cp.on(db, "challenges"):
        return {"card": None}
    page_ids = [i for i in (ids or "").split(",") if i][:40]
    from app.services import feed_cards as _fc
    can = {k for k in (kinds or "").split(",") if k in _fc.KINDS}       # feed_cards: what this app can show
    got = await challenge_card.pick(db, key=challenge_card.viewer_key(current_user, x_device_id),
                                    current_user=current_user, tab=tab, page=page, ids=page_ids, kinds=can)
    return got or {"card": None}


async def _card_challenge(db, challenge_id: str):
    from app.services import challenge_card, creator_push as _cp
    await _cp.require(db, challenge_card.SWITCH)
    if not ObjectId.is_valid(challenge_id) or not await db.challenges.find_one({"_id": ObjectId(challenge_id)}, {"_id": 1}):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")


@router.post("/{challenge_id}/card-seen")
async def feed_card_seen(challenge_id: str, current_user: Optional[str] = Depends(get_optional_active_user),
                         x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    from app.services import challenge_card
    db = get_database()
    await _card_challenge(db, challenge_id)
    n = await challenge_card.seen(db, challenge_card.viewer_key(current_user, x_device_id), challenge_id)
    return {"ok": True, "today": n}


@router.post("/{challenge_id}/card-dismiss")
async def feed_card_dismiss(challenge_id: str, current_user: Optional[str] = Depends(get_optional_active_user),
                            x_device_id: Optional[str] = Header(None, alias="X-Device-Id")):
    from app.services import challenge_card
    db = get_database()
    await _card_challenge(db, challenge_id)
    await challenge_card.dismiss(db, challenge_card.viewer_key(current_user, x_device_id), challenge_id)
    return {"ok": True}


@router.post("/{challenge_id}/card-join")
async def feed_card_join(challenge_id: str, current_user: Optional[str] = Depends(get_optional_active_user)):
    """Join tapped on a card (for the staff funnel). Signed-in people only count."""
    from app.services import challenge_card
    db = get_database()
    await _card_challenge(db, challenge_id)
    await challenge_card.joined_from_card(db, challenge_id, current_user)
    return {"ok": True}


@router.get("/{challenge_id}/card-funnel")
async def feed_card_funnel(challenge_id: str, admin: str = Depends(require_admin)):
    """Staff: cards served, seen, Join tapped, and of those people, how many posted."""
    from app.services import challenge_card
    db = get_database()
    if not ObjectId.is_valid(challenge_id):
        raise HTTPException(status_code=400, detail="Invalid challenge ID")
    ch = await db.challenges.find_one({"_id": ObjectId(challenge_id)})
    if not ch:
        raise HTTPException(status_code=404, detail="Challenge not found")
    return await challenge_card.funnel(db, ch)


@router.get("/{challenge_id}/leaderboard")
@_guest_safe.adults_only_for_guests
async def leaderboard(challenge_id: str, limit: int = Query(50, ge=1, le=100),
                      current_user: Optional[str] = Depends(get_optional_active_user)):
    db = get_database()
    if not ObjectId.is_valid(challenge_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid challenge ID")
    ch = await db.challenges.find_one({"_id": ObjectId(challenge_id)})
    if not ch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")
    from app.services import challenge_fair, creator_push as _cp
    # Same rule as the list: a sponsored challenge only exists for its countries
    # (and an adults-only one for known adults), even when opened by its link.
    sponsored = await _cp.on(db, svc.SPONSOR_SWITCH)
    if sponsored and isinstance(ch.get("sponsor"), dict):
        viewer = await db.users.find_one({"_id": ObjectId(current_user)},
                                         {"localization": 1, "date_of_birth": 1}) if current_user else None
        if not svc.sponsor_visible(ch, viewer):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")
    head = svc.public(ch, svc._utcnow())
    if sponsored:
        head = svc.with_sponsor(head, ch)        # the detail page shows the sponsor too, not only the list
    live = await _cp.on(db, svc.LIVE_SWITCH)
    if live:
        head.update(await svc.live_info(db, ch))
    if challenge_fair.fair(ch):
        rows = svc.without_example(ch, await challenge_fair.board(db, ch))
        out = {"challenge": head, "entries": rows[:limit], "mine": await challenge_fair.mine(db, ch, rows, current_user)}
    else:
        rows = svc.without_example(ch, await svc.ranking(db, ch))
        out = {"challenge": head, "entries": rows[:limit]}
    if live:
        views = await svc.views_of(db, [e["video_id"] for e in out["entries"]])
        out["entries"] = [{**e, "views": views.get(e["video_id"], 0)} for e in out["entries"]]
    # feed_challenge (2.3.83): country battle, the song, and "You're #47 of 312".
    from app.services import challenge_card
    if await _cp.on(db, challenge_card.SWITCH):
        viewer = await db.users.find_one({"_id": ObjectId(current_user)}, {"localization": 1}) \
            if current_user and ObjectId.is_valid(current_user) else None
        vc = ((viewer or {}).get("localization") or {}).get("country")
        head["battle"] = challenge_card.battle(await challenge_card.countries(db, ch), vc if isinstance(vc, str) else None)
        head["sound"] = await challenge_card.sound_of(db, ch)
        out["total"] = len(rows)
        if out.get("mine") is None:
            out["mine"] = await challenge_card.my_entry(db, ch, rows, current_user)
        elif isinstance(out.get("mine"), dict):
            out["mine"] = {**out["mine"], "of": len(rows)}
    return out


class LookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cover: Optional[str] = Field(None, max_length=1024)
    cover_small: Optional[str] = Field(None, max_length=1024)
    alt: Optional[str] = Field(None, max_length=200)
    example_video: Optional[str] = Field(None, max_length=40)
    sound_id: Optional[str] = Field(None, max_length=40)
    discover: bool = False
    # feed_challenge: words that say what fits (e.g. dance, food). Optional.
    themes: Optional[List[str]] = Field(None, max_length=10)


@router.put("/{challenge_id}/look")
async def set_look(challenge_id: str, body: LookIn, admin: str = Depends(require_admin)):
    """challenge_plus: cover picture (uploaded on the Admin page), an example
    video Wano picks (its creator can't win), a sound and a Discover banner."""
    db = get_database()
    if not ObjectId.is_valid(challenge_id):
        raise HTTPException(status_code=400, detail="Invalid challenge ID")
    ch = await db.challenges.find_one({"_id": ObjectId(challenge_id)})
    if not ch:
        raise HTTPException(status_code=404, detail="Challenge not found")
    from app.services.whats_new import _cdn
    for u in (body.cover, body.cover_small):
        if u is not None and not _cdn(u):
            raise HTTPException(400, "Pictures must be on Wano's own storage")
    if body.cover and not (body.alt or "").strip():
        raise HTTPException(400, "Describe the cover (for people using a screen reader)")
    look = {"cover": body.cover, "cover_small": body.cover_small, "alt": (body.alt or "").strip(),
            "discover": body.discover}
    if body.example_video:
        if not ObjectId.is_valid(body.example_video):
            raise HTTPException(400, "Invalid video")
        v = await db.videos.find_one({"_id": ObjectId(body.example_video), "is_active": True, "privacy": "public"},
                                     {"creator_id": 1})
        if not v:
            raise HTTPException(404, "That video isn't public")
        look.update({"example_video": body.example_video, "example_creator": v.get("creator_id")})
    if body.sound_id:
        # Only a sound from Wano's own music catalogue (in the library, or already used on a post).
        from app.services import songs
        if not await songs.find_song(body.sound_id) and \
                not await db.videos.find_one({"sound.id": body.sound_id, "is_active": True}, {"_id": 1}):
            raise HTTPException(404, "Sound not found in Wano's music")
        look["sound_id"] = body.sound_id
    if body.themes:
        clean = []
        for t in body.themes:
            w = str(t).strip().lstrip("#").lower()
            if not re.fullmatch(r"[a-z0-9_]{2,40}", w):
                raise HTTPException(400, "Themes are single words, like dance or food")
            clean.append(w)
        look["themes"] = sorted(set(clean))
    await db.challenges.update_one({"_id": ch["_id"]}, {"$set": {"look": look}})
    await admin_log.record(db, admin, "challenge_look", {"id": challenge_id})
    return svc.public({**ch, "look": look}, svc._utcnow())


class ChallengeEdit(BaseModel):
    title: Optional[str] = Field(None, min_length=2, max_length=80)
    description: Optional[str] = Field(None, max_length=500)
    hashtag: Optional[str] = None


@router.put("/{challenge_id}")
async def edit_challenge(challenge_id: str, body: ChallengeEdit, admin: str = Depends(require_admin)):
    """Fix the title or description any time; the hashtag only before it starts."""
    db = get_database()
    if not ObjectId.is_valid(challenge_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid challenge ID")
    ch = await db.challenges.find_one({"_id": ObjectId(challenge_id)})
    if not ch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found")
    upd = {}
    if body.title is not None:
        upd["title"] = body.title.strip()
    if body.description is not None:
        upd["description"] = body.description.strip()
    if body.hashtag is not None:
        if svc.state(ch, svc._utcnow()) != "upcoming":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="The hashtag can't change once the challenge has started")
        m = svc.HASHTAG.match(body.hashtag.strip())
        if not m:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="hashtag: 2-40 letters, numbers or _")
        upd["hashtag"] = m.group(1).lower()
    if upd:
        await db.challenges.update_one({"_id": ch["_id"]}, {"$set": upd})
        await admin_log.record(db, admin, "challenge_edit", {"id": challenge_id, **upd})
    return svc.public({**ch, **upd}, svc._utcnow())


class SponsorIn(BaseModel):
    """A brand paid Wano to run this challenge ("challenge_sponsor" switch). The brand pays the prizes itself."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=60)
    logo: Optional[str] = Field(None, max_length=1024)
    prize: str = Field(min_length=3, max_length=140)
    terms: str = Field(min_length=10, max_length=600)
    countries: list = Field(default_factory=list, max_length=20)
    adults_only: bool = False


@router.put("/{challenge_id}/sponsor")
async def set_sponsor(challenge_id: str, body: SponsorIn, admin: str = Depends(require_admin)):
    db = get_database()
    if not ObjectId.is_valid(challenge_id):
        raise HTTPException(status_code=404, detail="Challenge not found")
    sponsor = svc.clean_sponsor(body.model_dump())
    res = await db.challenges.update_one({"_id": ObjectId(challenge_id)}, {"$set": {"sponsor": sponsor}})
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Challenge not found")
    await admin_log.record(db, admin, "challenge_sponsor", {"id": challenge_id, "name": sponsor["name"]})
    return sponsor


@router.delete("/{challenge_id}/sponsor")
async def clear_sponsor(challenge_id: str, admin: str = Depends(require_admin)):
    db = get_database()
    if not ObjectId.is_valid(challenge_id):
        raise HTTPException(status_code=404, detail="Challenge not found")
    await db.challenges.update_one({"_id": ObjectId(challenge_id)}, {"$unset": {"sponsor": ""}})
    return {"ok": True}
