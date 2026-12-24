"""Hire a creator (app 2.3.82, Dec 2026). Behind the "hire" switch, off by default.

A local business or person posts a paid job ("Film my restaurant, 50,000 UGX"),
creators in that country apply, the poster picks one, a chat opens between the
two, the creator posts the video and links it, and the poster confirms it's done.
Both rate each other (thumbs up / down). Wano never holds or moves money: the
two agree how to pay in their chat, and the app says so on every job.

Pressure-tested rules:
- Scams. The classic fake job asks the creator to pay ("registration fee",
  "send airtime first") or moves them off Wano. A job that mentions paying a
  fee, deposits, airtime, mobile money, crypto, loans, phone numbers or links is
  refused, and the app tells creators "Never pay to get a job".
- Who can post: 18+ with a known birthday, an account 7+ days old with a phone
  number (like counted Show me votes), or 30+ days old without one. A poster's first 3 jobs wait for review
  in Admin. At most JOBS_PER_DAY a day and OPEN_MAX open at once.
- Who can apply: 18+, with at least one public post (so the poster sees real
  work), not blocked either way, never on their own job. APPLIES_PER_DAY a day.
- Ratings count only for jobs the poster confirmed, once each way, so a ring
  of fake jobs can't buy a reputation without a real picked creator, a real
  linked video and a confirmation.
- REPORTS_TO_HIDE reports hide a job; an admin can remove it for good.
- Jobs close after LIFE_DAYS. A picked creator who hasn't delivered can be
  unpicked by the poster; the job opens again.
"""

import re
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "hire"
TEXT_MIN, TEXT_MAX = 10, 300
NOTE_MAX = 200
LIFE_DAYS = 14
JOBS_PER_DAY = 2
OPEN_MAX = 5
APPLIES_PER_DAY = 10
APPLICANTS_MAX = 30
REVIEW_FIRST = 3
POST_NO_PHONE_DAYS = 30
REPORTS_TO_HIDE = 3
LIST_MAX = 30
PAY_MAX = 1_000_000_000
CURRENCIES = ("UGX", "KES", "TZS", "RWF", "BIF", "NGN", "GHS", "XOF", "XAF", "CDF", "ZAR", "ETB", "ZMW",
              "MWK", "USD", "GBP", "EUR", "CAD", "BRL")

# Asking the creator for money, or for a way around Wano's chat.
_SCAM = re.compile(
    r"\b(?:fees?|deposit|registration|register(?:ing)? fee|pay (?:to|before|first)|send (?:me )?(?:money|cash)|"
    r"airtime|mobile money|momo|m-?pesa|bitcoin|crypto|usdt|forex|investment|invest|loan|bank details|"
    r"account number|whats ?app me|call me|text me|telegram|dm me on)\b", re.I)
_PHONE = re.compile(r"(?:\+?\d[\d\s\-]{8,}\d)")


def _now() -> datetime:
    return datetime.utcnow()


def _oid(x, what="Not found") -> ObjectId:
    try:
        return ObjectId(str(x))
    except Exception:
        raise HTTPException(status_code=404, detail=what)


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


async def require(db):
    from app.services import creator_push
    await creator_push.require(db, SWITCH)


def check_text(text, words_blocked) -> str:
    from app.services import comment_guard, nudity_check, show_me
    if not isinstance(text, str):
        raise HTTPException(status_code=422, detail="Say what you'd like filmed")
    t = " ".join(text.split())
    if len(t) < TEXT_MIN:
        raise HTTPException(status_code=422, detail="Say a little more about the video you want")
    if len(t) > TEXT_MAX:
        raise HTTPException(status_code=422, detail=f"Keep it under {TEXT_MAX} letters")
    if comment_guard.has_link(t) or _PHONE.search(t):
        raise HTTPException(status_code=422, detail="Jobs can't have links or phone numbers. "
                                                    "Talk in Wano messages after you pick someone.")
    if _SCAM.search(t):
        raise HTTPException(status_code=422, detail="Jobs can't ask creators for money, fees or contact details. "
                                                    "Agree on payment in Wano messages after you pick someone.")
    if show_me._REFUSE_RE.search(t):
        raise HTTPException(status_code=422, detail="We can't post jobs about where people live, "
                                                    "their bodies or private details")
    if comment_guard.has_blocked_word(t, words_blocked) or nudity_check.text_verdict([t])[0] != "clean":
        raise HTTPException(status_code=422, detail="That job breaks Wano's rules")
    return t


def _can_post(u: dict, now: Optional[datetime] = None) -> bool:
    """A week old with a phone number (like a counted Show me vote), or a month old without one."""
    from app.services import show_me
    if show_me.counted_voter(u, now):
        return True
    made = u.get("created_at")
    made = made.replace(tzinfo=None) if isinstance(made, datetime) else None
    return bool(made and made <= (now or _now()) - timedelta(days=POST_NO_PHONE_DAYS))


NOT_YET = "New accounts can post jobs a week after joining with a phone number, or a month after joining"


def _post_check(u: dict) -> tuple:
    """(can post, why not), so the app can say so before anyone types a job."""
    from app.services import show_me
    if not show_me.adult(u):
        return False, show_me.not_adult_text(u, "posting jobs")
    if not _can_post(u):
        return False, NOT_YET
    return True, None


def _pay(amount, currency) -> tuple:
    if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount <= PAY_MAX:
        raise HTTPException(status_code=422, detail="Say how much you'll pay")
    if currency not in CURRENCIES:
        raise HTTPException(status_code=422, detail="Pick a currency")
    return amount, currency


async def _user(db, uid) -> dict:
    u = await db.users.find_one({"_id": _oid(uid)})
    if not u or u.get("is_active") is False or u.get("is_banned") is True or u.get("deleted_at"):
        raise HTTPException(status_code=403, detail="Not allowed")
    return u


def _country(u: dict) -> Optional[str]:
    c = (u.get("localization") or {}).get("country")
    return c.upper() if isinstance(c, str) and len(c) == 2 else None


async def _take(db, key: str, cap: int) -> bool:
    from app.services import show_me
    return await show_me._take(db, f"hire:{key}", cap, 24)


def _stats(u: Optional[dict]) -> dict:
    s = (u or {}).get("hire_stats")
    s = s if isinstance(s, dict) else {}
    n = lambda k: s.get(k) if isinstance(s.get(k), int) else 0  # noqa: E731
    return {"done": n("done"), "up": n("up"), "down": n("down"),
            "posted_done": n("posted_done"), "brand_up": n("brand_up"), "brand_down": n("brand_down")}


def _person(u: Optional[dict]) -> Optional[dict]:
    if not u:
        return None
    s = _stats(u)
    return {"id": str(u["_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
            "profile_picture": u.get("profile_picture") if isinstance(u.get("profile_picture"), str) else None,
            "followers": u.get("followers_count") if isinstance(u.get("followers_count"), int) else 0,
            "hired": s["done"], "up": s["up"], "down": s["down"]}


def _place_label(job: dict) -> Optional[str]:
    if not job.get("place_id"):
        return None
    from app.services import places
    places._ensure()
    p = places._PLACES.get(job["place_id"])
    return p["name"] if p else None


def out(job: dict, me: Optional[ObjectId], people: dict, now: Optional[datetime] = None) -> dict:
    now = now or _now()
    mine = bool(me and job.get("by") == me)
    poster = people.get(job.get("by"))
    applicants = job.get("applicants") or []
    applied = next((a for a in applicants if a.get("user_id") == me), None) if me else None
    picked = job.get("picked_id")
    state = job.get("state", "open")
    if state == "open" and job.get("expires_at") and job["expires_at"] <= now:
        state = "closed"
    o = {
        "id": str(job["_id"]), "text": job["text"], "pay": job["pay"], "currency": job["currency"],
        "place": _place_label(job), "country": job.get("country"), "state": state,
        "mine": mine, "applied": bool(applied), "picked_me": bool(me and picked == me),
        "applicants_count": len(applicants),
        "poster": _person(poster) if poster else None,
        "poster_rating": {"done": _stats(poster)["posted_done"], "up": _stats(poster)["brand_up"],
                          "down": _stats(poster)["brand_down"]} if poster else None,
        "video_id": str(job["video_id"]) if job.get("video_id") else None,
        "created_at": job["created_at"].isoformat() + "Z", "closes_at": job["expires_at"].isoformat() + "Z",
        "rated": bool((mine and job.get("rating_by_poster")) or (me and picked == me and job.get("rating_by_creator"))),
    }
    if mine:
        o["applicants"] = [{**(_person(people.get(a["user_id"])) or {"id": str(a["user_id"])}),
                            "note": a.get("note") or "", "at": a["at"].isoformat() + "Z"}
                           for a in applicants if people.get(a["user_id"])]
        o["picked"] = _person(people.get(picked)) if picked else None
        o["in_review"] = state == "review"
    return o


async def _people(db, jobs: List[dict]) -> dict:
    ids = set()
    for j in jobs:
        ids.add(j.get("by"))
        if j.get("picked_id"):
            ids.add(j["picked_id"])
        ids |= {a.get("user_id") for a in j.get("applicants") or []}
    ids.discard(None)
    if not ids:
        return {}
    return {u["_id"]: u async for u in db.users.find(
        {"_id": {"$in": list(ids)}, "is_active": {"$ne": False}, "is_banned": {"$ne": True}},
        {"username": 1, "display_name": 1, "profile_picture": 1, "followers_count": 1, "hire_stats": 1,
         "date_of_birth": 1})}


# ------------------------------------------------------------------ posting
async def create(db, me_id: str, *, text, pay, currency, place_id: Optional[str] = None) -> dict:
    from app.services import comment_guard, safe_mod, show_me
    await safe_mod.ensure_can(db, me_id, "post jobs")
    me = await _user(db, me_id)
    if not show_me.adult(me):
        raise HTTPException(status_code=403, detail=show_me.not_adult_text(me, "posting jobs"))
    if not _can_post(me):
        raise HTTPException(status_code=403, detail=NOT_YET)
    t = check_text(text, await comment_guard._blocked_words(db))
    amount, cur = _pay(pay, currency)
    country = _country(me)
    doc = {"text": t, "pay": amount, "currency": cur, "by": me["_id"], "created_at": _now(),
           "expires_at": _now() + timedelta(days=LIFE_DAYS), "applicants": [], "reports": [], "country": country}
    if place_id:
        from app.services import places
        p = await places.get(db, place_id)
        if not p:
            raise HTTPException(status_code=404, detail="Unknown place")
        doc["place_id"], doc["country"] = p["id"], p["country"].upper()
    if not doc["country"]:
        raise HTTPException(status_code=422, detail="Pick the town where the video should be filmed")
    if await db.hire_jobs.count_documents({"by": me["_id"], "state": {"$in": ["review", "open", "picked"]},
                                           "expires_at": {"$gt": _now()}}) >= OPEN_MAX:
        raise HTTPException(status_code=429, detail=f"You can have {OPEN_MAX} jobs open at once")
    if not await _take(db, f"post:{me['_id']}", JOBS_PER_DAY):
        raise HTTPException(status_code=429, detail=f"You can post {JOBS_PER_DAY} jobs a day")
    approved = await db.hire_jobs.count_documents({"by": me["_id"], "approved": True})
    doc["state"] = "open" if approved >= REVIEW_FIRST else "review"
    res = await db.hire_jobs.insert_one(doc)
    doc["_id"] = res.inserted_id
    return out(doc, me["_id"], {me["_id"]: me})


def _visible_q(now: datetime) -> dict:
    return {"state": "open", "expires_at": {"$gt": now}, "hidden": {"$ne": True}}


async def for_creator(db, me_id: str) -> dict:
    """Open jobs in my country, ones in my area first, newest first."""
    from app.services import show_me
    me = await _user(db, me_id)
    now = _now()
    country = _country(me)
    if not country:
        return {"jobs": [], "can_apply": False, "why": "Set your country in your profile to see jobs", "country": None,
                "can_post": False, "why_post": "Set your country in your profile to post jobs"}
    q = {**_visible_q(now), "country": country, "by": {"$ne": me["_id"]},
         "reports.user_id": {"$ne": me["_id"]}}
    rows = await db.hire_jobs.find(q).sort("created_at", -1).limit(LIST_MAX * 3).to_list(LIST_MAX * 3)
    blocked = show_me._ids(me.get("blocked_users")) | show_me._ids(me.get("blocked_by"))
    # Either side's own list counts, even if the other side's copy is missing.
    posters = list({r.get("by") for r in rows} - blocked)
    if posters:
        blocked |= {u["_id"] async for u in db.users.find(
            {"_id": {"$in": posters}, "blocked_users": me["_id"]}, {"_id": 1})}
    rows = [r for r in rows if r.get("by") not in blocked]
    area = show_me._place_of(me)
    if area:
        rows.sort(key=lambda r: 0 if r.get("place_id") == area.get("id") else 1)
    rows = rows[:LIST_MAX]
    people = await _people(db, rows)
    rows = [r for r in rows if people.get(r.get("by"))]
    ok, why = await _can_apply(db, me)
    can_post, why_post = _post_check(me)
    return {"jobs": [out(r, me["_id"], people, now) for r in rows], "can_apply": ok, "why": why, "country": country,
            "can_post": can_post, "why_post": why_post}


async def _can_apply(db, me: dict) -> tuple:
    from app.services import show_me
    from app.services.creators import _showable
    if not show_me.adult(me):
        return False, show_me.not_adult_text(me, "jobs")
    if not await db.videos.find_one({"creator_id": me["_id"], **_showable()}, {"_id": 1}):
        return False, "Post a video first so businesses can see your work"
    return True, None


async def mine(db, me_id: str) -> dict:
    me = await _user(db, me_id)
    rows = await db.hire_jobs.find({"by": me["_id"], "removed": {"$ne": True}}).sort("created_at", -1).limit(50).to_list(50)
    people = await _people(db, rows)
    people[me["_id"]] = me
    return {"jobs": [out(r, me["_id"], people) for r in rows]}


async def applied(db, me_id: str) -> dict:
    me = await _user(db, me_id)
    rows = await db.hire_jobs.find({"applicants.user_id": me["_id"], "removed": {"$ne": True}}
                                   ).sort("created_at", -1).limit(50).to_list(50)
    people = await _people(db, rows)
    return {"jobs": [out(r, me["_id"], people) for r in rows]}


async def one(db, me_id: str, jid: str) -> dict:
    """A job for its poster, its applicants and picked creator, or a creator in
    its country while it's open."""
    me = await _user(db, me_id)
    j = await _job(db, jid)
    involved = j.get("by") == me["_id"] or j.get("picked_id") == me["_id"] or any(
        a.get("user_id") == me["_id"] for a in j.get("applicants") or [])
    if not involved:
        now = _now()
        if (j.get("state") != "open" or j.get("hidden") or j["expires_at"] <= now or j.get("country") != _country(me)
                or any(r.get("user_id") == me["_id"] for r in j.get("reports") or [])):
            raise HTTPException(status_code=404, detail="This job has closed")
    people = await _people(db, [j])
    people[me["_id"]] = people.get(me["_id"]) or me
    o = out(j, me["_id"], people)
    if not involved:
        o["can_apply"], o["why"] = await _can_apply(db, me)
    return o


async def _job(db, jid: str) -> dict:
    j = await db.hire_jobs.find_one({"_id": _oid(jid), "removed": {"$ne": True}})
    if not j:
        raise HTTPException(status_code=404, detail="This job has closed")
    return j


async def _mine(db, me: dict, jid: str) -> dict:
    j = await _job(db, jid)
    if j.get("by") != me["_id"]:
        raise HTTPException(status_code=404, detail="Not found")
    return j


# ------------------------------------------------------------------ applying
async def apply(db, me_id: str, jid: str, note: str = "") -> dict:
    from app.services import comment_guard, safe_mod, show_me
    await safe_mod.ensure_can(db, me_id, "apply for jobs")
    me = await _user(db, me_id)
    ok, why = await _can_apply(db, me)
    if not ok:
        raise HTTPException(status_code=403, detail=why)
    now = _now()
    j = await db.hire_jobs.find_one({"_id": _oid(jid), **_visible_q(now)})
    if not j or j.get("country") != _country(me):
        raise HTTPException(status_code=404, detail="This job has closed")
    if j["by"] == me["_id"]:
        raise HTTPException(status_code=400, detail="That's your own job")
    poster = await db.users.find_one({"_id": j["by"]}, {"blocked_users": 1, "blocked_by": 1})
    if not poster or show_me._blocked({**me}, {**poster, "_id": j["by"]}):
        raise HTTPException(status_code=404, detail="This job has closed")
    n = " ".join((note or "").split())[:NOTE_MAX] if isinstance(note, str) else ""
    if n:
        if comment_guard.has_link(n) or _PHONE.search(n) or _SCAM.search(n):
            raise HTTPException(status_code=422, detail="Notes can't have links, phone numbers or money requests")
        if comment_guard.has_blocked_word(n, await comment_guard._blocked_words(db)):
            raise HTTPException(status_code=422, detail="That note breaks Wano's rules")
    if any(a.get("user_id") == me["_id"] for a in j.get("applicants") or []):
        return {"applied": True}
    if len(j.get("applicants") or []) >= APPLICANTS_MAX:
        raise HTTPException(status_code=409, detail="This job has enough people already")
    if not await _take(db, f"apply:{me['_id']}", APPLIES_PER_DAY):
        raise HTTPException(status_code=429, detail=f"You can apply for {APPLIES_PER_DAY} jobs a day")
    r = await db.hire_jobs.update_one(
        {"_id": j["_id"], "applicants.user_id": {"$ne": me["_id"]}, f"applicants.{APPLICANTS_MAX - 1}": {"$exists": False}},
        {"$push": {"applicants": {"user_id": me["_id"], "note": n, "at": now}}})
    if r.modified_count:
        await _push_one(db, j["by"], "Someone wants your job",
                        f"@{me.get('username') or 'A creator'} applied to film “{j['text'][:60]}”",
                        {"type": "hire_applied", "job_id": str(j["_id"])})
    return {"applied": True}


async def withdraw(db, me_id: str, jid: str) -> dict:
    me = await _user(db, me_id)
    await db.hire_jobs.update_one({"_id": _oid(jid), "picked_id": {"$ne": me["_id"]}},
                                  {"$pull": {"applicants": {"user_id": me["_id"]}}})
    return {"applied": False}


# ------------------------------------------------------------------ the poster decides
async def pick(db, me_id: str, jid: str, creator_id: str) -> dict:
    me = await _user(db, me_id)
    j = await _mine(db, me, jid)
    if j.get("state") != "open" or j["expires_at"] <= _now():
        raise HTTPException(status_code=409, detail="This job isn't open")
    cid = _oid(creator_id)
    if not any(a.get("user_id") == cid for a in j.get("applicants") or []):
        raise HTTPException(status_code=404, detail="They haven't applied")
    creator = await _user(db, cid)
    r = await db.hire_jobs.update_one({"_id": j["_id"], "state": "open"},
                                      {"$set": {"state": "picked", "picked_id": cid, "picked_at": _now()}})
    if not r.modified_count:
        raise HTTPException(status_code=409, detail="This job isn't open")
    conv = await _open_chat(db, me, creator)
    # Everyone else who applied hears it went to someone else (instead of waiting for ever).
    for a in j.get("applicants") or []:
        if a.get("user_id") != cid:
            await _push_one(db, a["user_id"], "This job went to someone else",
                            f"“{j['text'][:60]}” went to another creator. Keep an eye on Jobs for new ones.",
                            {"type": "hire_not_picked", "job_id": str(j["_id"])})
    await _push_one(db, cid, "You got the job",
                    f"@{me.get('username') or 'Someone'} picked you to film “{j['text'][:60]}”. Agree on the details in messages.",
                    {"type": "hire_picked", "job_id": str(j["_id"]), "conversation_id": conv})
    return {"picked": True, "conversation_id": conv}


async def _open_chat(db, a: dict, b: dict) -> Optional[str]:
    """Both said yes to working together: an active chat, not a request."""
    from app.services import messages
    if messages._minor(a) or messages._minor(b):
        return None
    lo, hi = sorted([a["_id"], b["_id"]], key=str)
    key = f"{lo}:{hi}"
    now = _now()
    doc = await db.conversations.find_one({"key": key})
    if doc:
        if doc.get("state") == "request":
            await db.conversations.update_one({"_id": doc["_id"]}, {"$set": {"state": "active", "requester": None}})
        return str(doc["_id"])
    from pymongo.errors import DuplicateKeyError
    try:
        res = await db.conversations.insert_one({
            "key": key, "members": [lo, hi], "state": "active", "requester": None, "requester_sent": 0,
            "created_at": now, "last_at": now, "m": {str(lo): {"unread": 0}, str(hi): {"unread": 0}}, "via": "hire"})
        return str(res.inserted_id)
    except DuplicateKeyError:
        doc = await db.conversations.find_one({"key": key})
        return str(doc["_id"]) if doc else None


async def unpick(db, me_id: str, jid: str) -> dict:
    """The picked creator didn't deliver: the job opens again (they stay out of it)."""
    me = await _user(db, me_id)
    j = await _mine(db, me, jid)
    if j.get("state") != "picked" or j.get("video_id"):
        raise HTTPException(status_code=409, detail="Nothing to undo")
    await db.hire_jobs.update_one({"_id": j["_id"], "state": "picked"},
                                  {"$set": {"state": "open"}, "$unset": {"picked_id": "", "picked_at": ""},
                                   "$pull": {"applicants": {"user_id": j.get("picked_id")}}})
    return {"picked": False}


async def close(db, me_id: str, jid: str) -> dict:
    me = await _user(db, me_id)
    j = await _mine(db, me, jid)
    if j.get("state") in ("done", "closed"):
        return {"state": j["state"]}
    if j.get("video_id"):
        raise HTTPException(status_code=409, detail="The video is in: say if it's done instead")
    await db.hire_jobs.update_one({"_id": j["_id"]}, {"$set": {"state": "closed", "closed_at": _now()}})
    return {"state": "closed"}


# ------------------------------------------------------------------ delivering
async def deliver(db, me_id: str, jid: str, video_id: str) -> dict:
    me = await _user(db, me_id)
    j = await _job(db, jid)
    if j.get("state") != "picked" or j.get("picked_id") != me["_id"]:
        raise HTTPException(status_code=404, detail="This job isn't yours")
    from app.services.creators import _showable
    v = await db.videos.find_one({"_id": _oid(video_id), "creator_id": me["_id"], **_showable(),
                                  "moderation.state": {"$nin": ["held", "removed"]}}, {"created_at": 1})
    if not v:
        raise HTTPException(status_code=404, detail="Post not found")
    made = v.get("created_at")
    made = made.replace(tzinfo=None) if isinstance(made, datetime) else None
    if not made or made < j["picked_at"] - timedelta(minutes=5):
        raise HTTPException(status_code=422, detail="Link a video you posted for this job")
    await db.hire_jobs.update_one({"_id": j["_id"]}, {"$set": {"video_id": v["_id"], "delivered_at": _now()}})
    await _push_one(db, j["by"], "Your video is in", f"@{me.get('username') or 'Your creator'} posted the video for "
                    f"“{j['text'][:60]}”. Watch it and say if it's done.",
                    {"type": "hire_delivered", "job_id": str(j["_id"]), "video_id": str(v["_id"])})
    return {"delivered": True}


async def done(db, me_id: str, jid: str, good: bool) -> dict:
    """The poster confirms and rates the creator. Counts once."""
    me = await _user(db, me_id)
    j = await _mine(db, me, jid)
    if j.get("state") != "picked" or not j.get("video_id"):
        raise HTTPException(status_code=409, detail="The video isn't in yet")
    r = await db.hire_jobs.update_one({"_id": j["_id"], "state": "picked"},
                                      {"$set": {"state": "done", "done_at": _now(),
                                                "rating_by_poster": 1 if good else -1}})
    if r.modified_count:
        await db.users.update_one({"_id": j["picked_id"]},
                                  {"$inc": {"hire_stats.done": 1, f"hire_stats.{'up' if good else 'down'}": 1}})
        await db.users.update_one({"_id": me["_id"]}, {"$inc": {"hire_stats.posted_done": 1}})
        await _push_one(db, j["picked_id"], "Job done", f"@{me.get('username') or 'They'} marked your video done. "
                        "Rate how it went.", {"type": "hire_done", "job_id": str(j["_id"])})
    return {"state": "done"}


async def rate_poster(db, me_id: str, jid: str, good: bool) -> dict:
    me = await _user(db, me_id)
    j = await _job(db, jid)
    if j.get("state") != "done" or j.get("picked_id") != me["_id"]:
        raise HTTPException(status_code=404, detail="Not found")
    r = await db.hire_jobs.update_one({"_id": j["_id"], "rating_by_creator": {"$exists": False}},
                                      {"$set": {"rating_by_creator": 1 if good else -1}})
    if r.modified_count:
        await db.users.update_one({"_id": j["by"]}, {"$inc": {f"hire_stats.{'brand_up' if good else 'brand_down'}": 1}})
    return {"rated": True}


async def report(db, me_id: str, jid: str, reason: str) -> dict:
    me = await _user(db, me_id)
    j = await _job(db, jid)
    r = await db.hire_jobs.update_one({"_id": j["_id"], "reports.user_id": {"$ne": me["_id"]}},
                                      {"$push": {"reports": {"user_id": me["_id"], "reason": reason[:40], "at": _now()}}})
    if r.modified_count and len(j.get("reports") or []) + 1 >= REPORTS_TO_HIDE:
        await db.hire_jobs.update_one({"_id": j["_id"]}, {"$set": {"hidden": True}})
    return {"reported": True}


async def person(db, uid: str) -> dict:
    u = await db.users.find_one({"_id": _oid(uid), "is_active": {"$ne": False}}, {"hire_stats": 1})
    if not u:
        raise HTTPException(status_code=404, detail="Not found")
    s = _stats(u)
    return {"hired": s["done"], "up": s["up"], "down": s["down"], "posted_done": s["posted_done"],
            "brand_up": s["brand_up"], "brand_down": s["brand_down"]}


async def _push_one(db, uid: ObjectId, title: str, body: str, data: dict):
    from app.services import growth_notifications as g
    u = await db.users.find_one({"_id": uid}, {"expo_push_tokens": 1, "notification_prefs": 1})
    if not u:
        return
    prefs = u.get("notification_prefs") if isinstance(u.get("notification_prefs"), dict) else {}
    if prefs.get("hire") is False:
        return
    for t in g._tokens(u):
        try:
            await g._send_one(t, body[:178], data, title)
        except Exception:
            pass


# ------------------------------------------------------------------ admin
async def admin_view(db) -> dict:
    now = _now()
    rows = await db.hire_jobs.find({"removed": {"$ne": True}, "$or": [
        {"state": "review"}, {"hidden": True}, {"reports.0": {"$exists": True}},
        {"created_at": {"$gte": now - timedelta(days=7)}}]}).sort("created_at", -1).limit(200).to_list(200)
    people = await _people(db, rows)
    out_rows = []
    for r in rows:
        p = people.get(r.get("by")) or {}
        out_rows.append({"id": str(r["_id"]), "text": r["text"], "pay": r["pay"], "currency": r["currency"],
                         "country": r.get("country"), "place": _place_label(r), "state": r.get("state"),
                         "hidden": r.get("hidden") is True, "reports": len(r.get("reports") or []),
                         "applicants": len(r.get("applicants") or []), "by": p.get("username"),
                         "created_at": r["created_at"].isoformat() + "Z"})
    return {"jobs": out_rows, "waiting": sum(1 for r in rows if r.get("state") == "review")}


async def admin_decide(db, jid: str, action: str) -> dict:
    j = await db.hire_jobs.find_one({"_id": _oid(jid)})
    if not j:
        raise HTTPException(status_code=404, detail="Not found")
    if action == "approve":
        await db.hire_jobs.update_one({"_id": j["_id"]}, {"$set": {"approved": True, "hidden": False,
                                                                    **({"state": "open"} if j.get("state") == "review" else {})}})
    else:
        await db.hire_jobs.update_one({"_id": j["_id"]}, {"$set": {"removed": True, "state": "closed"}})
    return {"ok": True}


async def ensure_indexes(db):
    await db.hire_jobs.create_index([("country", 1), ("state", 1), ("created_at", -1)])
    await db.hire_jobs.create_index([("by", 1), ("created_at", -1)])
    await db.hire_jobs.create_index("applicants.user_id")
