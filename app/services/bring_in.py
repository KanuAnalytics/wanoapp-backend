"""Creators coming over from other apps (Dec 2026). Each part has its own switch, all off:

- "bring_in": a creator posts videos they first made for TikTok, Instagram,
  YouTube... marked "First posted on TikTok · Mar 2026". Those posts fill the
  channel and reach the creator's followers, but they are not new: they never
  get a new post's first viewers or starter audience, never fill the New tab
  and never notify followers (50 old videos must not ping everyone 50 times).
  BRING_PER_DAY a day, BRING_TOTAL in all, on top of the usual post limits.
- "mark_check": every new video is read (a few frames, tesseract OCR) for
  another app's logo (TikTok, Instagram, CapCut, Likee, Snapchat, Kwai...) and
  the @name printed with it.
    * no mark: nothing happens;
    * a mark with the creator's own name (a handle they saved or verified, or
      their Wano username), or no readable name: the post stays up for their
      followers but isn't pushed to strangers (For You, trending, first
      viewers), like Instagram does; the creator is told how to get full reach;
    * a mark with SOMEONE ELSE's name: it's their video. Held for review
      (private until a person decides), and the creator is told why.
  Wano never removes or blurs another app's logo.
- Handles: a creator says which TikTok/Instagram/YouTube account is theirs.
  Unverified, it's only used to recognise their own watermark. "tiktok_verify"
  adds TikTok's official Login Kit: with the creator's permission Wano reads
  their TikTok username and real follower and like counts. A verified handle is
  shown on their profile as its own line ("Verified on TikTok · 120K
  followers"), never added to Wano numbers. When someone verifies a handle,
  anyone else who claimed it loses the claim and their posts carrying that
  name are held.
- "fan_link" (find_friends.py): a creator's invite link becomes "Follow @name
  on Wano"; people who join through it follow them at once.
- "founding": the first FOUNDING_SPOTS creators per country, picked by Wano,
  get a numbered, permanent Founding Creator badge (Wano can take it back for
  reposting others' work).
"""

import asyncio
import logging
import re
import secrets
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

from bson import ObjectId
from fastapi import HTTPException
from pymongo import ReturnDocument

logger = logging.getLogger(__name__)

SWITCH = "bring_in"
MARK_SWITCH = "mark_check"
TIKTOK_SWITCH = "tiktok_verify"
FOUNDING_SWITCH = "founding"

SOURCES = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube", "facebook": "Facebook",
           "snapchat": "Snapchat", "other": "another app"}
HANDLE_APPS = ("tiktok", "instagram", "youtube")
BRING_PER_DAY = 30
BRING_TOTAL = 300
OLDEST = date(2014, 1, 1)
_HANDLE = re.compile(r"^[a-z0-9._]{2,30}$")

# What another app prints on a saved video, as OCR reads it (lower case, no spaces).
APP_MARKS = {
    "tiktok": ("tiktok", "tlktok", "tiktck", "tik tok"),
    "instagram": ("instagram", "lnstagram"),
    "capcut": ("capcut", "cap cut"),
    "likee": ("likee",),
    "snapchat": ("snapchat",),
    "kwai": ("kwai",),
    "triller": ("triller",),
    "youtube": ("youtube shorts", "youtubeshorts"),
    "vmate": ("vmate",),
}
_AT = re.compile(r"@([A-Za-z0-9._]{2,30})")
MARK_FRAMES = 4
MARK_BATCH = 12
MARK_DAYS = 2

FOUNDING_SPOTS = 100
FOUNDING_MIN_POSTS = 3
FOUNDING_DAYS = 60
FOUNDING_CLEAN_DAYS = 90

TIKTOK_AUTH = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_USER = "https://open.tiktokapis.com/v2/user/info/"
TIKTOK_SCOPES = "user.info.basic,user.info.profile,user.info.stats"
STATE_MINUTES = 15


def _now() -> datetime:
    return datetime.utcnow()


def _oid(x, what="Not found") -> ObjectId:
    try:
        return ObjectId(str(x))
    except Exception:
        raise HTTPException(status_code=404, detail=what)


async def on(db, key: str = SWITCH) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, key)


async def require(db, key: str = SWITCH):
    from app.services import creator_push
    await creator_push.require(db, key)


# ------------------------------------------------------------------ bringing videos in

def _first_posted(v) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        v = v.date()
    if isinstance(v, str):
        try:
            v = date.fromisoformat(v[:10])
        except ValueError:
            raise HTTPException(status_code=422, detail="Pick when you first posted it")
    if not isinstance(v, date) or not OLDEST <= v <= _now().date():
        raise HTTPException(status_code=422, detail="Pick when you first posted it")
    return datetime(v.year, v.month, v.day)


async def prepare(db, user_id: str, source, first_posted=None) -> dict:
    """The fields a brought-in post carries, or {} with the switch off (the post is then an ordinary one)."""
    if not source or not await on(db):
        return {}
    if source not in SOURCES:
        raise HTTPException(status_code=422, detail="Pick where you first posted it")
    oid = ObjectId(user_id)
    since = _now() - timedelta(days=1)
    if await db.videos.count_documents({"creator_id": oid, "brought_in": {"$exists": True},
                                        "created_at": {"$gte": since}}) >= BRING_PER_DAY:
        raise HTTPException(status_code=429, detail=f"You can bring in {BRING_PER_DAY} videos a day. More tomorrow.")
    if await db.videos.count_documents({"creator_id": oid, "brought_in": {"$exists": True}}) >= BRING_TOTAL:
        raise HTTPException(status_code=429, detail=f"You've brought in {BRING_TOTAL} videos, the most there can be")
    out = {"brought_in": source}
    fp = _first_posted(first_posted)
    if fp:
        out["first_posted"] = fp
    return out


def label(video: dict) -> Optional[str]:
    """ "First posted on TikTok · Mar 2026" for a brought-in post."""
    src = video.get("brought_in")
    if src not in SOURCES:
        return None
    fp = video.get("first_posted")
    when = f" · {fp.strftime('%b %Y')}" if isinstance(fp, datetime) else ""
    return f"First posted on {SOURCES[src]}{when}"


# Filters the other feeds use: brought-in posts aren't new, watermarked ones aren't pushed to strangers.
NOT_BROUGHT_IN = {"brought_in": {"$exists": False}}
NOT_LIMITED = {"reach_limited": {"$ne": True}}


# ------------------------------------------------------------------ handles

def clean_handle(v) -> Optional[str]:
    if v is None:
        return None
    h = str(v).strip().lstrip("@").lower()
    if h.startswith("http"):
        h = h.rstrip("/").split("/")[-1].lstrip("@")
    if not _HANDLE.match(h):
        raise HTTPException(status_code=422, detail="That doesn't look like a username")
    return h


def handles_of(u: Optional[dict]) -> Dict[str, dict]:
    h = (u or {}).get("handles")
    return h if isinstance(h, dict) else {}


def own_names(u: Optional[dict]) -> set:
    """Names that count as this creator's own on a watermark."""
    names = {str(v.get("name")).lower() for v in handles_of(u).values() if isinstance(v, dict) and v.get("name")}
    if (u or {}).get("username"):
        names.add(str(u["username"]).lower())
    return names


async def set_handles(db, me_id: str, body: dict) -> dict:
    await require(db)
    me = await db.users.find_one({"_id": _oid(me_id)}, {"handles": 1})
    cur = handles_of(me)
    sets, unsets = {}, {}
    for app_ in HANDLE_APPS:
        if app_ not in body:
            continue
        h = clean_handle(body[app_]) if body[app_] else None
        if (cur.get(app_) or {}).get("verified") and h != (cur.get(app_) or {}).get("name"):
            raise HTTPException(status_code=409, detail=f"Your {SOURCES[app_]} account is verified. Disconnect it first.")
        if h is None:
            unsets[f"handles.{app_}"] = ""
            continue
        if await db.users.find_one({"_id": {"$ne": me["_id"]}, f"handles.{app_}.name": h,
                                    f"handles.{app_}.verified": True}, {"_id": 1}):
            raise HTTPException(status_code=409, detail=f"Another Wano account verified that {SOURCES[app_]} account")
        sets[f"handles.{app_}"] = {"name": h, "verified": False, "at": _now()}
    upd = {}
    if sets:
        upd["$set"] = sets
    if unsets:
        upd["$unset"] = unsets
    if upd:
        await db.users.update_one({"_id": me["_id"]}, upd)
    return await mine(db, me_id)


def public_elsewhere(u: Optional[dict]) -> List[dict]:
    """Only verified accounts are shown to others (an unverified claim could be anyone)."""
    out = []
    for app_, v in handles_of(u).items():
        if isinstance(v, dict) and v.get("verified") and app_ in HANDLE_APPS:
            out.append({"app": app_, "name": v.get("name"), "followers": v.get("followers"), "likes": v.get("likes")})
    return out


async def mine(db, me_id: str) -> dict:
    me = await db.users.find_one({"_id": _oid(me_id)}, {"handles": 1, "username": 1})
    brought = await db.videos.count_documents({"creator_id": me["_id"], "brought_in": {"$exists": True}})
    today = await db.videos.count_documents({"creator_id": me["_id"], "brought_in": {"$exists": True},
                                             "created_at": {"$gte": _now() - timedelta(days=1)}})
    return {"handles": {k: {"name": v.get("name"), "verified": bool(v.get("verified")), "followers": v.get("followers")}
                        for k, v in handles_of(me).items() if isinstance(v, dict)},
            "brought_in": brought, "left_today": max(0, BRING_PER_DAY - today), "left_total": max(0, BRING_TOTAL - brought),
            "sources": SOURCES, "tiktok_verify": await on(db, TIKTOK_SWITCH) and _tiktok_keys() is not None}


# ------------------------------------------------------------------ TikTok Login Kit

def _tiktok_keys() -> Optional[Tuple[str, str]]:
    import os
    from app.core.config import settings
    key = getattr(settings, "TIKTOK_CLIENT_KEY", None) or os.environ.get("TIKTOK_CLIENT_KEY")
    secret = getattr(settings, "TIKTOK_CLIENT_SECRET", None) or os.environ.get("TIKTOK_CLIENT_SECRET")
    return (key, secret) if key and secret else None


def _redirect() -> str:
    from app.core.config import settings
    return f"{settings.BACKEND_URL.rstrip('/')}/api/v1/bring-in/tiktok/callback"


async def tiktok_start(db, me_id: str) -> dict:
    await require(db, TIKTOK_SWITCH)
    keys = _tiktok_keys()
    if not keys:
        raise HTTPException(status_code=503, detail="TikTok sign-in isn't set up yet")
    state = secrets.token_urlsafe(24)
    await db.oauth_states.insert_one({"_id": state, "user_id": _oid(me_id), "app": "tiktok", "at": _now()})
    from urllib.parse import urlencode
    q = urlencode({"client_key": keys[0], "scope": TIKTOK_SCOPES, "response_type": "code",
                   "redirect_uri": _redirect(), "state": state})
    return {"url": f"{TIKTOK_AUTH}?{q}"}


async def _tiktok_exchange(code: str) -> dict:
    """The TikTok account behind this sign-in: {username, followers, likes, open_id}."""
    import httpx
    key, secret = _tiktok_keys()
    async with httpx.AsyncClient(timeout=15.0) as c:
        t = await c.post(TIKTOK_TOKEN, data={"client_key": key, "client_secret": secret, "code": code,
                                             "grant_type": "authorization_code", "redirect_uri": _redirect()},
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
        tok = t.json() if t.status_code == 200 else {}
        access = tok.get("access_token")
        if not access:
            raise HTTPException(status_code=400, detail="TikTok didn't confirm the sign-in")
        u = await c.get(TIKTOK_USER, params={"fields": "open_id,username,display_name,follower_count,likes_count,video_count"},
                        headers={"Authorization": f"Bearer {access}"})
        user = ((u.json() if u.status_code == 200 else {}).get("data") or {}).get("user") or {}
    if not user.get("username") or not user.get("open_id"):
        raise HTTPException(status_code=400, detail="TikTok didn't share the account name")
    n = lambda k: user.get(k) if isinstance(user.get(k), int) and user.get(k) >= 0 else None  # noqa: E731
    return {"username": str(user["username"]).lower(), "open_id": str(user["open_id"]),
            "followers": n("follower_count"), "likes": n("likes_count"), "videos": n("video_count")}


async def tiktok_finish(db, code: str, state: str) -> ObjectId:
    await require(db, TIKTOK_SWITCH)
    s = await db.oauth_states.find_one_and_delete({"_id": state if isinstance(state, str) else "", "app": "tiktok"})
    if not s or s["at"] < _now() - timedelta(minutes=STATE_MINUTES):
        raise HTTPException(status_code=400, detail="That sign-in ran out of time. Try again.")
    acct = await _tiktok_exchange(code)
    me = s["user_id"]
    await on_verified(db, "tiktok", acct["username"], me)
    await db.users.update_one({"_id": me}, {"$set": {"handles.tiktok": {
        "name": acct["username"], "verified": True, "open_id": acct["open_id"], "followers": acct["followers"],
        "likes": acct["likes"], "videos": acct["videos"], "at": _now()}}})
    return me


async def on_verified(db, app_: str, handle: str, owner: ObjectId) -> int:
    """The real owner verified this handle: others lose the claim, and their posts carrying it are held."""
    from app.services import moderation
    held = 0
    async for u in db.users.find({"_id": {"$ne": owner}, f"handles.{app_}.name": handle}, {"_id": 1}):
        await db.users.update_one({"_id": u["_id"]}, {"$unset": {f"handles.{app_}": ""}})
        async for v in db.videos.find({"creator_id": u["_id"], "mark.names": handle, "moderation.state": {"$ne": "held"}},
                                      {"_id": 1}):
            await db.videos.update_one({"_id": v["_id"]}, {"$set": {"mark.state": "not_theirs"}})
            if await moderation.hold(db, v["_id"]):
                held += 1
    return held


async def disconnect(db, me_id: str, app_: str) -> dict:
    if app_ not in HANDLE_APPS:
        raise HTTPException(status_code=404, detail="Not found")
    await db.users.update_one({"_id": _oid(me_id)}, {"$unset": {f"handles.{app_}": ""}})
    return await mine(db, me_id)


# ------------------------------------------------------------------ watermarks

def _squash(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").lower())


def marks_in(text: str) -> List[str]:
    t = _squash(text)
    flat = t.replace(" ", "")
    return sorted(app_ for app_, words in APP_MARKS.items() if any(w in t or w.replace(" ", "") in flat for w in words))


def names_in(text: str) -> List[str]:
    return sorted({m.group(1).lower().rstrip(".") for m in _AT.finditer(text or "")})


def decide(apps: List[str], names: List[str], own: set) -> str:
    """clean | own | not_theirs (see the top of this file)."""
    if not apps:
        return "clean"
    if names and not any(n in own for n in names):
        return "not_theirs"
    return "own"


async def check_video(db, video: dict) -> str:
    from app.services import chat_media, moderation, nudity_check
    r = await db.videos.update_one({"_id": video["_id"], "mark": {"$exists": False}},
                                   {"$set": {"mark": {"state": "working", "at": _now()}}})
    if not getattr(r, "modified_count", 0):
        return "skipped"
    urls = nudity_check.frame_urls(video)[:MARK_FRAMES]
    pics = await nudity_check._pictures(urls)
    loop = asyncio.get_running_loop()
    texts = [await loop.run_in_executor(None, chat_media.words_in, p) for p in pics]
    apps, names = marks_in("\n".join(texts)), names_in("\n".join(texts))
    owner = await db.users.find_one({"_id": video.get("creator_id")}, {"handles": 1, "username": 1})
    state = decide(apps, names, own_names(owner)) if pics else "unchecked"
    sets = {"mark": {"state": state, "apps": apps, "names": names[:5], "at": _now()}}
    if state in ("own", "not_theirs"):
        sets["reach_limited"] = True
    await db.videos.update_one({"_id": video["_id"]}, {"$set": sets})
    if state == "not_theirs":
        await moderation.hold(db, video["_id"])
        await _tell(db, video.get("creator_id"), "This video is on hold",
                    f"It carries @{names[0]}'s name from {apps[0].title()}. Only post videos you made. "
                    "Wano will look at it; if it's yours, connect that account in Bring your videos.")
    elif state == "own":
        await _tell(db, video.get("creator_id"), "Upload the clean version to reach more people",
                    f"Your video shows the {apps[0].title()} logo, so Wano shows it to your followers only. "
                    "Post the original from your gallery (without the logo) and Wano can show it to everyone.")
    return state


async def _tell(db, uid, title: str, body: str) -> None:
    try:
        from app.services import hire
        await hire._push_one(db, uid, title, body, {"type": "bring_in"})
    except Exception:
        pass


async def sweep(db, batch: int = MARK_BATCH) -> dict:
    """New video posts not looked at yet (GrowthLoop, "mark_check")."""
    out = {"checked": 0}
    if not await on(db, MARK_SWITCH):
        return out
    since = _now() - timedelta(days=MARK_DAYS)
    rows = [v async for v in db.videos.find({"mark": {"$exists": False}, "media_type": {"$ne": "photo"},
                                             "is_active": True, "isReadyToStream": {"$ne": False},
                                             "created_at": {"$gte": since}}).sort("created_at", -1).limit(batch)]
    for v in rows:
        try:
            if (await check_video(db, v)) != "skipped":
                out["checked"] += 1
        except Exception:
            logger.exception("mark check failed for %s", v.get("_id"))
            await db.videos.update_one({"_id": v["_id"], "mark.state": "working"}, {"$unset": {"mark": ""}})
    return out


async def admin_marks(db) -> List[dict]:
    rows = [v async for v in db.videos.find({"mark.state": {"$in": ["not_theirs", "own"]}},
                                            {"creator_id": 1, "mark": 1, "urls": 1, "created_at": 1, "moderation": 1}
                                            ).sort("created_at", -1).limit(200)]
    users = {u["_id"]: u async for u in db.users.find({"_id": {"$in": list({r["creator_id"] for r in rows})}},
                                                      {"username": 1, "handles": 1})}
    return [{"video_id": str(r["_id"]), "username": (users.get(r["creator_id"]) or {}).get("username"),
             "state": r["mark"]["state"], "apps": r["mark"].get("apps", []), "names": r["mark"].get("names", []),
             "their_handles": sorted(own_names(users.get(r["creator_id"]))), "thumbnail": (r.get("urls") or {}).get("thumbnail"),
             "held": (r.get("moderation") or {}).get("state") == "held"} for r in rows]


async def admin_clear_mark(db, admin: str, vid: str) -> dict:
    """A person looked: it's theirs after all. Full reach again (unhold separately in Reported posts if held)."""
    await db.videos.update_one({"_id": _oid(vid)}, {"$set": {"mark.state": "cleared", "mark.by": admin},
                                                   "$unset": {"reach_limited": ""}})
    return {"ok": True}


# ------------------------------------------------------------------ Founding Creators

def founding_of(u: Optional[dict]) -> dict:
    f = (u or {}).get("founding")
    return f if isinstance(f, dict) else {}


def founding_public(u: Optional[dict]) -> Optional[dict]:
    f = founding_of(u)
    if f.get("state") != "approved":
        return None
    return {"country": f.get("country"), "number": f.get("number")}


async def _taken(db, country: str) -> int:
    return await db.users.count_documents({"founding.state": "approved", "founding.country": country})


async def _founding_check(db, u: dict) -> Tuple[bool, Optional[str]]:
    from app.services import business, show_me
    if not show_me.adult(u):
        return False, show_me.not_adult_text(u, "Founding Creator")
    if not u.get("phone_number"):
        return False, "Add a phone number to your account first"
    if not business.country_of(u):
        return False, "Add your country to your profile first"
    since = _now() - timedelta(days=FOUNDING_DAYS)
    from app.services.creators import _showable
    n = await db.videos.count_documents({"creator_id": u["_id"], **_showable(), **NOT_BROUGHT_IN,
                                         "created_at": {"$gte": since}, "moderation.state": {"$nin": ["held", "removed"]}})
    if n < FOUNDING_MIN_POSTS:
        return False, f"Post {FOUNDING_MIN_POSTS - n} more new video{'s' if FOUNDING_MIN_POSTS - n != 1 else ''} on Wano first (brought-in videos don't count)"
    if await db.warnings.count_documents({"user": u["_id"], "at": {"$gte": _now() - timedelta(days=FOUNDING_CLEAN_DAYS)}}):
        return False, f"No warnings in the last {FOUNDING_CLEAN_DAYS} days"
    if await db.videos.count_documents({"creator_id": u["_id"], "mark.state": "not_theirs"}):
        return False, "Remove videos that carry other people's names first"
    return True, None


async def founding_status(db, me_id: str) -> dict:
    await require(db, FOUNDING_SWITCH)
    from app.services import business
    me = await db.users.find_one({"_id": _oid(me_id)})
    country = business.country_of(me)
    taken = await _taken(db, country) if country else 0
    f = founding_of(me)
    ok, why = await _founding_check(db, me) if f.get("state") in (None, "declined") else (False, None)
    full = taken >= FOUNDING_SPOTS
    return {"country": country, "taken": taken, "total": FOUNDING_SPOTS, "left": max(0, FOUNDING_SPOTS - taken),
            "state": f.get("state") or "none", "number": f.get("number"), "reason": f.get("reason"),
            "can_apply": ok and not full and f.get("state") in (None, "declined"), "why_not": "All spots are taken" if full else why}


async def founding_counts(db, country: str) -> dict:
    """Public: how many spots are left in a country (the app's and website's counter)."""
    await require(db, FOUNDING_SWITCH)
    c = (country or "").upper()
    if not re.fullmatch(r"[A-Z]{2}", c):
        raise HTTPException(status_code=422, detail="Country code like UG")
    taken = await _taken(db, c)
    return {"country": c, "taken": taken, "total": FOUNDING_SPOTS, "left": max(0, FOUNDING_SPOTS - taken)}


async def founding_apply(db, me_id: str) -> dict:
    st = await founding_status(db, me_id)
    if not st["can_apply"]:
        raise HTTPException(status_code=403, detail=st["why_not"] or "You can't apply now")
    await db.users.update_one({"_id": _oid(me_id)}, {"$set": {"founding": {"state": "waiting", "country": st["country"],
                                                                         "applied_at": _now()}}})
    return await founding_status(db, me_id)


async def founding_admin(db) -> List[dict]:
    rows = [u async for u in db.users.find({"founding.state": {"$in": ["waiting", "approved"]}},
                                           {"username": 1, "display_name": 1, "founding": 1, "followers_count": 1, "handles": 1}
                                           ).sort("founding.applied_at", 1).limit(500)]
    out = []
    for u in rows:
        f = founding_of(u)
        out.append({"user_id": str(u["_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
                    "state": f.get("state"), "country": f.get("country"), "number": f.get("number"),
                    "followers": u.get("followers_count", 0), "elsewhere": public_elsewhere(u)})
    return out


async def founding_decide(db, admin: str, uid: str, action: str, reason: str = "") -> dict:
    u = await db.users.find_one({"_id": _oid(uid)}, {"founding": 1})
    f = founding_of(u)
    if not f:
        raise HTTPException(status_code=404, detail="No application")
    if action == "approve":
        if f.get("state") != "waiting":
            raise HTTPException(status_code=409, detail="Only waiting applications")
        c = f["country"]
        if await _taken(db, c) >= FOUNDING_SPOTS:
            raise HTTPException(status_code=409, detail="All spots in this country are taken")
        # The number comes from a counter per country, so two approvals at once never share one.
        ctr = await db.counters.find_one_and_update({"_id": f"founding:{c}"}, {"$inc": {"n": 1}},
                                                    upsert=True, return_document=ReturnDocument.AFTER)
        await db.users.update_one({"_id": u["_id"]}, {"$set": {"founding.state": "approved", "founding.number": ctr["n"],
                                                              "founding.at": _now(), "founding.by": admin}})
        await _tell(db, u["_id"], "You're a Founding Creator", f"Founding Creator #{ctr['n']} in your country. It stays on your profile.")
        return {"ok": True, "number": ctr["n"]}
    if action in ("decline", "revoke"):
        await db.users.update_one({"_id": u["_id"]}, {"$set": {"founding.state": "declined", "founding.reason": reason[:200],
                                                              "founding.by": admin}, "$unset": {"founding.number": ""}})
        return {"ok": True}
    raise HTTPException(status_code=422, detail="approve, decline or revoke")


async def ensure_indexes(db) -> None:
    await db.videos.create_index([("mark", 1), ("created_at", -1)], sparse=True)
    await db.videos.create_index([("creator_id", 1), ("brought_in", 1)], sparse=True)
    await db.users.create_index("handles.tiktok.name", sparse=True)
    await db.users.create_index([("founding.state", 1), ("founding.country", 1)], sparse=True)
