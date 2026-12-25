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
from typing import Dict, List, Optional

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
        "level": job.get("level") or "ready",
        "mine": mine, "applied": bool(applied), "picked_me": bool(me and picked == me),
        "applicants_count": len(applicants),
        "poster": _person(poster) if poster else None,
        "poster_rating": {"done": _stats(poster)["posted_done"], "up": _stats(poster)["brand_up"],
                          "down": _stats(poster)["brand_down"]} if poster else None,
        "video_id": str(job["video_id"]) if job.get("video_id") else None,
        "created_at": job["created_at"].isoformat() + "Z", "closes_at": job["expires_at"].isoformat() + "Z",
        "rated": bool((mine and job.get("rating_by_poster")) or (me and picked == me and job.get("rating_by_creator"))),
        # hire_front: asked directly (only that creator sees it)
        "for_you": bool(me and job.get("invite") == me),
        "direct": bool(job.get("invite")),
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
FRONT_SWITCH = "hire_front"   # "Hire a creator" up front, and the Hire button on profiles


async def create(db, me_id: str, *, text, pay, currency, place_id: Optional[str] = None, level: str = "ready",
                 invite: Optional[str] = None) -> dict:
    from app.services import comment_guard, safe_mod, show_me
    await safe_mod.ensure_can(db, me_id, "post jobs")
    me = await _user(db, me_id)
    if not show_me.adult(me):
        raise HTTPException(status_code=403, detail=show_me.not_adult_text(me, "posting jobs"))
    if not _can_post(me):
        raise HTTPException(status_code=403, detail=NOT_YET)
    from app.services import business
    ok, why = await business.job_check(db, me)
    if not ok:
        raise HTTPException(status_code=403, detail=why)
    t = check_text(text, await comment_guard._blocked_words(db))
    amount, cur = _pay(pay, currency)
    country = _country(me)
    if level not in ("ready", "pro"):
        raise HTTPException(status_code=422, detail="Pick who can apply")
    doc = {"text": t, "pay": amount, "currency": cur, "by": me["_id"], "created_at": _now(), "level": level,
           "expires_at": _now() + timedelta(days=LIFE_DAYS), "applicants": [], "reports": [], "country": country}
    # hire_front: "Hire" on a creator's profile. The job is shown to that creator
    # only; they're asked once it's live. Only Hire-ready creators can be asked, in
    # the poster's country, never someone either side blocked (so it can't be used
    # to message strangers). All the usual job checks above still apply.
    target = None
    if invite:
        from app.services import creator_push, show_me
        if not await creator_push.on(db, FRONT_SWITCH):
            raise HTTPException(status_code=404, detail="Not found")
        target = await db.users.find_one({"_id": _oid(invite, "That creator isn't available"), "is_active": {"$ne": False},
                                          "is_banned": {"$ne": True}})
        if not target or not is_hire_ready(target) or target["_id"] == me["_id"]:
            raise HTTPException(status_code=404, detail="That creator isn't taking jobs right now")
        if show_me._blocked({**me}, {**target}):
            raise HTTPException(status_code=404, detail="That creator isn't taking jobs right now")
        doc["invite"] = target["_id"]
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
    if target is not None and _country(target) and doc["country"] != _country(target):
        raise HTTPException(status_code=422, detail="That creator is in another country")
    doc["state"] = "open" if approved >= REVIEW_FIRST else "review"
    res = await db.hire_jobs.insert_one(doc)
    doc["_id"] = res.inserted_id
    if target is not None and doc["state"] == "open":
        await _ask_invited(db, doc, me)
    return out(doc, me["_id"], {me["_id"]: me})


def _visible_q(now: datetime) -> dict:
    return {"state": "open", "expires_at": {"$gt": now}, "hidden": {"$ne": True}}


def _for_me(me_id) -> dict:
    """Open jobs plus jobs addressed to me; never someone else's direct job."""
    return {"$or": [{"invite": {"$exists": False}}, {"invite": None}, {"invite": me_id}]}


async def _ask_invited(db, job: dict, poster: Optional[dict] = None):
    poster = poster or await db.users.find_one({"_id": job["by"]}, {"username": 1, "display_name": 1}) or {}
    who = poster.get("display_name") or (f"@{poster['username']}" if poster.get("username") else "A business")
    await _push_one(db, job["invite"], "Someone wants to hire you",
                    f"{who} wants you to film: “{job['text'][:60]}”",
                    {"type": "hire_invite", "job_id": str(job["_id"])})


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
         "reports.user_id": {"$ne": me["_id"]}, **_for_me(me["_id"])}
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
    if can_post:
        from app.services import business
        can_post, why_post = await business.job_check(db, me)
    return {"jobs": [out(r, me["_id"], people, now) for r in rows], "can_apply": ok, "why": why, "country": country,
            "can_post": can_post, "why_post": why_post, "ready": _ready(me).get("state") or "none"}


async def _can_apply(db, me: dict) -> tuple:
    from app.services import show_me
    if not show_me.adult(me):
        return False, show_me.not_adult_text(me, "jobs")
    st = _ready(me).get("state")
    if st == "paused":
        return False, "Wano is looking at your recent jobs before you apply again"
    if st != "approved":
        return False, "Become Hire-ready to apply: meet the checklist, then send Wano your 3 best videos"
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
                or (j.get("invite") and j["invite"] != me["_id"])
                or any(r.get("user_id") == me["_id"] for r in j.get("reports") or [])):
            raise HTTPException(status_code=404, detail="This job has closed")
    people = await _people(db, [j])
    people[me["_id"]] = people.get(me["_id"]) or me
    o = out(j, me["_id"], people)
    if not involved:
        o["can_apply"], o["why"] = await _can_apply(db, me)
    if o.get("applicants"):
        # What the business decides on: the show reel and real numbers, not follower counts alone.
        r = await rules(db)
        for a in o["applicants"]:
            uid = ObjectId(a["id"])
            u = await db.users.find_one({"_id": uid}, {"hire_ready": 1, "followers_count": 1, "hire_stats": 1}) or {}
            m = await metrics(db, uid)
            a["views_30"], a["finish_rate"] = m["views_30"], m["finish_rate"]
            a["pro"] = pro_ok(m, r, u)
            a["reel"] = []
            async for v in db.videos.find({"_id": {"$in": _ready(u).get("reel") or []}}, {"urls": 1}):
                a["reel"].append({"id": str(v["_id"]), "thumbnail": (v.get("urls") or {}).get("thumbnail")})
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
    if j.get("invite") and j["invite"] != me["_id"]:
        raise HTTPException(status_code=404, detail="This job has closed")
    if j["by"] == me["_id"]:
        raise HTTPException(status_code=400, detail="That's your own job")
    if j.get("level") == "pro" and not pro_ok(await metrics(db, me["_id"]), await rules(db), me):
        raise HTTPException(status_code=403, detail="This job is for Pro creators only")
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


async def done(db, me_id: str, jid: str, good: bool, on_time: Optional[bool] = None) -> dict:
    """The poster confirms and rates the creator (quality, and on time). Counts once.
    PAUSE_AFTER_BAD quality thumbs-down since Wano approved them pause the badge."""
    me = await _user(db, me_id)
    j = await _mine(db, me, jid)
    if j.get("state") != "picked" or not j.get("video_id"):
        raise HTTPException(status_code=409, detail="The video isn't in yet")
    r = await db.hire_jobs.update_one({"_id": j["_id"], "state": "picked"},
                                      {"$set": {"state": "done", "done_at": _now(),
                                                "rating_by_poster": 1 if good else -1,
                                                **({"on_time": bool(on_time)} if on_time is not None else {})}})
    if r.modified_count:
        incs = {"hire_stats.done": 1, f"hire_stats.{'up' if good else 'down'}": 1}
        if on_time is not None:
            incs[f"hire_stats.{'on_time' if on_time else 'late'}"] = 1
        if not good:
            incs["hire_ready.bad_since"] = 1
        after = await db.users.find_one_and_update({"_id": j["picked_id"]}, {"$inc": incs}, return_document=True)
        if not good and _ready(after or {}).get("state") == "approved" and \
                _num(_ready(after or {}).get("bad_since")) >= PAUSE_AFTER_BAD:
            await db.users.update_one({"_id": j["picked_id"], "hire_ready.state": "approved"},
                                      {"$set": {"hire_ready.state": "paused", "hire_ready.paused_at": _now()}})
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
    u = await db.users.find_one({"_id": _oid(uid), "is_active": {"$ne": False}}, {"hire_stats": 1, "hire_ready": 1})
    if not u:
        raise HTTPException(status_code=404, detail="Not found")
    s = _stats(u)
    return {"hired": s["done"], "up": s["up"], "down": s["down"], "posted_done": s["posted_done"],
            "brand_up": s["brand_up"], "brand_down": s["brand_down"],
            # hire_front: shows the Hire button on their profile
            "hire_ready": is_hire_ready(u)}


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
        if j.get("invite") and j.get("state") == "review":
            await _ask_invited(db, j)          # the creator hears about it once it's live
    else:
        await db.hire_jobs.update_one({"_id": j["_id"]}, {"$set": {"removed": True, "state": "closed"}})
    return {"ok": True}


async def ensure_indexes(db):
    await db.hire_jobs.create_index([("country", 1), ("state", 1), ("created_at", -1)])
    await db.hire_jobs.create_index([("by", 1), ("created_at", -1)])
    await db.hire_jobs.create_index("applicants.user_id")


# ------------------------------------------------------------------ Hire-ready (who may apply)
# Two gates, chosen Dec 2026:
#  1. Numbers, to send a show reel: an established, consistent creator whose
#     videos people really watch (RULES, editable in Admin > Hire jobs > Rules).
#  2. Wano watches the 3-video show reel against five points (QUALITY) and
#     approves ("Hire-ready", may apply) or declines with the points that fell
#     short; a declined creator can send a new reel after RETRY_DAYS.
# Pro: Hire-ready plus PRO_* numbers and good ratings. A job can be "Pro only".
# Two quality thumbs-down from businesses since approval pause the badge until
# Wano looks again.

QUALITY = [
    ("original", "Original idea", "Their own concept, not a copy or a repost"),
    ("hook", "The hook", "It grabs attention in the first 2 seconds"),
    ("picture", "Clear picture", "Steady, well lit, in focus"),
    ("sound", "Clean sound", "Voice and music clear, no wind or noise"),
    ("story", "Tells a story", "A beginning, middle and end, even in 30 seconds"),
]
QUALITY_KEYS = [q[0] for q in QUALITY]
RETRY_DAYS = 30
REEL_SIZE = 3
PAUSE_AFTER_BAD = 2
DEFAULT_RULES = {
    "account_days": 60, "videos": 20, "post_days_30": 8, "views_30": 5000, "finish_rate": 0.25,
    "proven_post": True, "phone": True, "clean_days": 180, "category_posts": 3,
    "pro_views_30": 30000, "pro_followers": 1000, "pro_good_jobs": 3,
}
# A post "passed with strangers": its first For You viewers stayed (creators._stage).
PROVEN_MIN_FY, PROVEN_AVG, PROVEN_FINISH = 30, 0.4, 0.25


async def rules(db) -> dict:
    doc = await db.hire_rules.find_one({"_id": "rules"}) or {}
    out = dict(DEFAULT_RULES)
    for k, v in DEFAULT_RULES.items():
        got = doc.get(k)
        if isinstance(v, bool):
            if isinstance(got, bool):
                out[k] = got
        elif isinstance(v, float):
            if isinstance(got, (int, float)) and not isinstance(got, bool) and 0 <= got <= 1:
                out[k] = float(got)
        elif isinstance(got, int) and not isinstance(got, bool) and 0 <= got <= 10_000_000:
            out[k] = got
    return out


async def set_rules(db, changes: dict) -> dict:
    clean = {}
    for k, v in (changes or {}).items():
        if k not in DEFAULT_RULES:
            continue
        d = DEFAULT_RULES[k]
        if isinstance(d, bool) and isinstance(v, bool):
            clean[k] = v
        elif isinstance(d, float) and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1:
            clean[k] = float(v)
        elif isinstance(d, int) and not isinstance(d, bool) and isinstance(v, int) and not isinstance(v, bool) \
                and 0 <= v <= 10_000_000:
            clean[k] = v
    if clean:
        await db.hire_rules.update_one({"_id": "rules"}, {"$set": {**clean, "at": _now()}}, upsert=True)
    return await rules(db)


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v > 0 else 0.0


async def metrics(db, uid: ObjectId, now: Optional[datetime] = None) -> dict:
    """What the rules look at, for one creator. All from Wano's own records:
    views once per viewer and never the creator's own (creators.record_view)."""
    from app.services.creators import _showable
    now = now or _now()
    since30 = now - timedelta(days=30)
    u = await db.users.find_one({"_id": uid}) or {}
    made = u.get("created_at")
    made = made.replace(tzinfo=None) if isinstance(made, datetime) else None
    vids = [v async for v in db.videos.find({"creator_id": uid, **_showable()},
                                            {"created_at": 1, "category": 1, "shares_count": 1, "bookmarks_count": 1,
                                             "urls": 1, "title": 1, "description": 1}).sort("created_at", -1).limit(500)]
    days = {v["created_at"].replace(tzinfo=None).date() for v in vids
            if isinstance(v.get("created_at"), datetime) and v["created_at"].replace(tzinfo=None) >= since30}
    views30 = 0.0
    shares30 = 0.0
    async for d in db.creator_daily.find({"creator_id": uid, "day": {"$gte": since30}}, {"views": 1, "shares": 1}):
        views30 += _num(d.get("views"))
        shares30 += _num(d.get("shares"))
    recent_ids = [v["_id"] for v in vids[:30]]
    seen = fin = 0.0
    proven = False
    rewatch = 0.0
    async for r in db.video_reach.find({"_id": {"$in": recent_ids}} if recent_ids else {"_id": None}):
        seen += _num(r.get("views"))
        fin += _num(r.get("finished"))
        fy = _num(r.get("fy_views"))
        if fy >= PROVEN_MIN_FY and (_num(r.get("fy_portion_sum")) / fy >= PROVEN_AVG
                                    or _num(r.get("fy_finished")) / fy >= PROVEN_FINISH):
            proven = True
    if not proven and vids:
        async for r in db.video_reach.find({"_id": {"$in": [v["_id"] for v in vids[30:200]]}, "fy_views": {"$gte": PROVEN_MIN_FY}}):
            fy = _num(r.get("fy_views"))
            if _num(r.get("fy_portion_sum")) / fy >= PROVEN_AVG or _num(r.get("fy_finished")) / fy >= PROVEN_FINISH:
                proven = True
                break
    cats: Dict[str, int] = {}
    for v in vids:
        c = v.get("category")
        if isinstance(c, str) and c:
            cats[c] = cats.get(c, 0) + 1
    top_cat = max(cats.items(), key=lambda kv: kv[1]) if cats else (None, 0)
    rules_ = await rules(db)
    clean_since = now - timedelta(days=rules_["clean_days"])
    warned = await db.warnings.count_documents({"user": uid, "withdrawn": {"$ne": True}, "at": {"$gte": clean_since}})
    limited = await db.mod_actions.count_documents({"target_user": uid, "kind": {"$in": ["limit", "suspend", "ban"]},
                                                    "state": "done", "at": {"$gte": clean_since}})
    copied = await db.videos.count_documents({"creator_id": uid, "originality.state": "rejected",
                                              "originality.at": {"$gte": clean_since}})
    clean = not (warned or limited or copied or u.get("is_banned") is True or (u.get("mod_state") or {}).get("state"))
    saves = sum(_num(v.get("bookmarks_count")) for v in vids[:30])
    return {
        "account_days": int((now - made).days) if made else 0,
        "videos": len(vids), "post_days_30": len(days), "views_30": int(views30),
        "finish_rate": round(fin / seen, 3) if seen else 0.0,
        "proven_post": proven, "phone": bool(u.get("phone_number")), "clean": clean,
        "category": top_cat[0], "category_posts": top_cat[1],
        "followers": int(_num(u.get("followers_count"))),
        "good_jobs": int(_num(((u.get("hire_stats") or {}).get("up")))),
        # For sorting the review queue only, never to approve anyone.
        "shares_per_1k": round(1000 * shares30 / views30, 1) if views30 else 0.0,
        "saves_per_1k": round(1000 * saves / seen, 1) if seen else 0.0,
    }


def checklist(m: dict, r: dict) -> List[dict]:
    from app.services.points import ALL_CATEGORIES
    pct = lambda x: f"{round(x * 100)}%"  # noqa: E731
    items = [
        ("account_days", "Account age", f"{m['account_days']} of {r['account_days']} days", m["account_days"] >= r["account_days"]),
        ("videos", "Public videos", f"{m['videos']} of {r['videos']}", m["videos"] >= r["videos"]),
        ("post_days_30", "Days you posted (last 30)", f"{m['post_days_30']} of {r['post_days_30']}", m["post_days_30"] >= r["post_days_30"]),
        ("views_30", "Real views (last 30 days)", f"{m['views_30']:,} of {r['views_30']:,}", m["views_30"] >= r["views_30"]),
        ("finish_rate", "Watched to the end", f"{pct(m['finish_rate'])} of {pct(r['finish_rate'])}", m["finish_rate"] >= r["finish_rate"]),
    ]
    if r["proven_post"]:
        items.append(("proven_post", "A video Wano pushed to more people", "Done" if m["proven_post"] else "Not yet",
                      m["proven_post"]))
    if r["phone"]:
        items.append(("phone", "Phone number on your account", "Done" if m["phone"] else "Add one in Settings", m["phone"]))
    items.append(("clean", f"No warnings in the last {r['clean_days']} days", "Clean" if m["clean"] else "Not yet", m["clean"]))
    if r["category_posts"]:
        cat = ALL_CATEGORIES.get(m["category"] or "", None)
        items.append(("category", "Your category", f"{cat} ({m['category_posts']} videos)" if cat else "Pick a category when you post",
                      m["category_posts"] >= r["category_posts"]))
    return [{"key": k, "label": l, "progress": p, "ok": ok} for k, l, p, ok in items]


def _ready(u: dict) -> dict:
    h = u.get("hire_ready")
    return h if isinstance(h, dict) else {}


def is_hire_ready(u: Optional[dict]) -> bool:
    return _ready(u or {}).get("state") == "approved"


def pro_ok(m: dict, r: dict, u: dict) -> bool:
    return (is_hire_ready(u) and m["views_30"] >= r["pro_views_30"] and m["followers"] >= r["pro_followers"]
            and m["good_jobs"] >= r["pro_good_jobs"])


async def ready_status(db, me_id: str) -> dict:
    """The creator's own view: the checklist, their badge and what they can do next."""
    from app.services import show_me
    me = await _user(db, me_id)
    r = await rules(db)
    m = await metrics(db, me["_id"])
    items = checklist(m, r)
    h = _ready(me)
    state = h.get("state") or "none"
    adult = show_me.adult(me)
    retry_at = h.get("retry_at")
    can_send = adult and all(i["ok"] for i in items) and state in ("none", "declined") and (
        not isinstance(retry_at, datetime) or retry_at <= _now())
    pro = pro_ok(m, r, me)
    pro_items = [
        {"key": "pro_views_30", "label": "Real views (last 30 days)", "progress": f"{m['views_30']:,} of {r['pro_views_30']:,}",
         "ok": m["views_30"] >= r["pro_views_30"]},
        {"key": "pro_followers", "label": "Followers", "progress": f"{m['followers']:,} of {r['pro_followers']:,}",
         "ok": m["followers"] >= r["pro_followers"]},
        {"key": "pro_good_jobs", "label": "Jobs rated 👍", "progress": f"{m['good_jobs']} of {r['pro_good_jobs']}",
         "ok": m["good_jobs"] >= r["pro_good_jobs"]},
    ]
    return {"state": state, "adult": adult, "why_not_adult": None if adult else show_me.not_adult_text(me, "jobs"),
            "checklist": items, "can_send": can_send,
            "retry_at": retry_at.isoformat() + "Z" if isinstance(retry_at, datetime) and retry_at > _now() else None,
            "reasons": [{"key": q[0], "label": q[1], "tip": q[2]} for q in QUALITY if q[0] in (h.get("reasons") or [])],
            "quality": [{"key": q[0], "label": q[1], "tip": q[2]} for q in QUALITY],
            "pro": pro, "pro_checklist": pro_items, "reel": [str(x) for x in h.get("reel") or []]}


async def send_reel(db, me_id: str, video_ids: list) -> dict:
    from app.services import safe_mod
    from app.services.creators import _showable
    await safe_mod.ensure_can(db, me_id, "send a show reel")
    st = await ready_status(db, me_id)
    if st["state"] == "waiting":
        raise HTTPException(status_code=409, detail="Your show reel is with Wano already")
    if st["state"] in ("approved", "paused"):
        raise HTTPException(status_code=409, detail="You're already Hire-ready" if st["state"] == "approved"
                            else "Wano is looking at your recent jobs")
    if not st["can_send"]:
        raise HTTPException(status_code=403, detail=st["why_not_adult"] or (
            f"You can send a new show reel after {st['retry_at'][:10]}" if st["retry_at"]
            else "Finish the checklist first"))
    ids = []
    for v in video_ids if isinstance(video_ids, list) else []:
        if isinstance(v, str) and ObjectId.is_valid(v) and ObjectId(v) not in ids:
            ids.append(ObjectId(v))
    if len(ids) != REEL_SIZE:
        raise HTTPException(status_code=422, detail=f"Pick your {REEL_SIZE} best videos")
    me_oid = ObjectId(me_id)
    n = await db.videos.count_documents({"_id": {"$in": ids}, "creator_id": me_oid, **_showable(),
                                         "moderation.state": {"$nin": ["held", "removed"]},
                                         "originality.state": {"$ne": "rejected"}})
    if n != REEL_SIZE:
        raise HTTPException(status_code=422, detail="Pick 3 of your own public videos")
    await db.users.update_one({"_id": me_oid}, {"$set": {"hire_ready": {
        "state": "waiting", "reel": ids, "sent_at": _now(), "reasons": [], "bad_since": 0}}})
    return {"state": "waiting"}


async def admin_reels(db) -> dict:
    """The review queue, best signals first (signals only sort; Wano decides)."""
    rows = []
    async for u in db.users.find({"hire_ready.state": "waiting"}).limit(200):
        m = await metrics(db, u["_id"])
        reel = []
        async for v in db.videos.find({"_id": {"$in": _ready(u).get("reel") or []}},
                                      {"urls": 1, "title": 1, "description": 1}):
            reel.append({"id": str(v["_id"]), "thumbnail": (v.get("urls") or {}).get("thumbnail"),
                         "caption": (v.get("title") or v.get("description") or "")[:120]})
        score = m["shares_per_1k"] + m["saves_per_1k"] + 100 * m["finish_rate"]
        rows.append({"user_id": str(u["_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
                     "sent_at": _ready(u)["sent_at"].isoformat() + "Z" if isinstance(_ready(u).get("sent_at"), datetime) else None,
                     "metrics": m, "reel": reel, "score": round(score, 1)})
    rows.sort(key=lambda r: -r["score"])
    return {"reels": rows, "quality": [{"key": q[0], "label": q[1], "tip": q[2]} for q in QUALITY]}


async def admin_decide_reel(db, admin_id: str, uid: str, action: str, reasons: list) -> dict:
    u = await db.users.find_one({"_id": _oid(uid)})
    if not u or _ready(u).get("state") not in ("waiting", "paused"):
        raise HTTPException(status_code=404, detail="Nothing to decide")
    now = _now()
    if action == "approve":
        await db.users.update_one({"_id": u["_id"]}, {"$set": {"hire_ready.state": "approved", "hire_ready.decided_at": now,
                                                               "hire_ready.by": admin_id, "hire_ready.reasons": [],
                                                               "hire_ready.bad_since": 0}})
        await _push_one(db, u["_id"], "You're Hire-ready", "Wano watched your show reel: you can now apply for paid jobs.",
                        {"type": "hire_ready", "screen": "hire"})
        return {"state": "approved"}
    picked = [k for k in QUALITY_KEYS if k in (reasons or [])]
    if not picked:
        raise HTTPException(status_code=422, detail="Pick what fell short")
    await db.users.update_one({"_id": u["_id"]}, {"$set": {"hire_ready.state": "declined", "hire_ready.decided_at": now,
                                                           "hire_ready.by": admin_id, "hire_ready.reasons": picked,
                                                           "hire_ready.retry_at": now + timedelta(days=RETRY_DAYS)}})
    labels = ", ".join(q[1] for q in QUALITY if q[0] in picked)
    await _push_one(db, u["_id"], "About your show reel", f"Not yet. Work on: {labels}. You can send a new reel in "
                    f"{RETRY_DAYS} days.", {"type": "hire_ready", "screen": "hire"})
    return {"state": "declined"}


async def readout(db) -> dict:
    """How many creators would meet the bar today (creators who posted in the last 30 days)."""
    from app.services.creators import _showable
    r = await rules(db)
    since = _now() - timedelta(days=30)
    ids = await db.videos.distinct("creator_id", {**_showable(), "created_at": {"$gte": since}})
    counts = {"active_creators": 0, "meet_numbers": 0, "hire_ready": 0, "pro": 0, "waiting": 0}
    near: Dict[str, int] = {}
    for uid in ids[:3000]:
        u = await db.users.find_one({"_id": uid})
        if not u:
            continue
        counts["active_creators"] += 1
        m = await metrics(db, uid)
        items = checklist(m, r)
        missing = [i["key"] for i in items if not i["ok"]]
        if not missing:
            counts["meet_numbers"] += 1
        elif len(missing) == 1:
            near[missing[0]] = near.get(missing[0], 0) + 1
        st = _ready(u).get("state")
        counts["hire_ready"] += st == "approved"
        counts["waiting"] += st == "waiting"
        counts["pro"] += pro_ok(m, r, u)
    return {**counts, "one_short": near, "rules": r}
