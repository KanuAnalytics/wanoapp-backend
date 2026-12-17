"""Show me: ask a place or a creator to film something (app 2.3.75, Dec 2026).

Behind the "show_me" switch, off by default.

- A request asks a PLACE ("Show me Kumi") or a CREATOR. Only adults with a
  known birthday of 18+ can be asked or can film place requests; anyone signed
  in can ask. A creator can turn requests off (users.show_me_off).
- Place requests go first to creators whose area is in or near the town, then
  widen every WIDEN_DAYS: nearby (REGION_KM), the whole country, everyone.
  Posts carry no town, so "near" is the creator's picked area (users.area).
- "Me too" votes. Only accounts older than 7 days with a phone count in the
  main number; the rest (and votes from the WhatsApp page) are kept apart.
- A creator claims a request (lapses after 72 hours), then posts a normal
  video linked as the answer. Several creators may answer. Everyone who asked
  or voted gets a push, a banner and a "Your answers" row.
- Every request is checked like a comment (blocked words, links, porn words),
  and asks for a home, a person's body or private details are refused. New
  accounts' requests wait for review in Admin. Requests close after 14 days.
- The asker's name and city appear on the answer only if they allow it and
  are 16+ with a known birthday. City only, never closer.
"""

import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException

logger = logging.getLogger(__name__)

SWITCH = "show_me"
TEXT_MIN, TEXT_MAX = 3, 200
LIFE_DAYS = 14
CLAIM_HOURS = 72
WIDEN_DAYS = 3
LOCAL_KM, REGION_KM = 25.0, 150.0
NEW_ACCOUNT_DAYS = 7
ASKS_PER_DAY = 5
VOTES_PER_HOUR = 60
WEB_VOTES_PER_HOUR = 20
LIST_MAX = 10
REPORTS_TO_HIDE = 3
ADULT = 18

# Asks we refuse outright: where someone lives, their body, private details.
_REFUSE = [r"\bwhere (?:does |do )?(?:she|he|they|you) (?:live|stay|sleep)\b", r"\b(?:home|house) address\b",
           r"\byour (?:house|home|bedroom|room)\b", r"\bphone number\b", r"\bwhatsapp number\b",
           r"\bin (?:the )?(?:bath|shower)\b", r"\bundress(?:ing)?\b", r"\bnaked\b", r"\bbikini\b",
           r"\b(?:your|her|his) (?:body|chest|boobs?|breasts?|butt|bum|legs|thighs)\b", r"\btwerk(?:ing)? for me\b",
           r"\bshow (?:me )?(?:your|her|his) (?:face|kids?|children|wife|husband)\b",
           r"\b(?:school|class) ?(?:girls?|boys?|kids|children)\b", r"\bpassword\b", r"\bmobile money\b",
           r"\bpin\b"]
_REFUSE_RE = re.compile("|".join(_REFUSE), re.I)
# Requests that film people or sacred places: the claim shows a reminder to ask first.
_PERMISSION = re.compile(r"\b(?:wedding|burial|funeral|ceremony|initiation|imbalu|church|mosque|shrine|"
                         r"rock paintings?|heritage|tomb|kasubi|ritual|circumcision|prayer|baptism)\b", re.I)
_WORD = re.compile(r"[a-z]{3,}")
_STOP = {"the", "and", "show", "you", "your", "for", "with", "from", "how", "what", "can", "please", "film",
         "video", "some", "people", "this", "that", "are", "our", "make", "see", "want", "would", "like"}


def _now() -> datetime:
    return datetime.utcnow()


def _oid(x, what="Not found") -> ObjectId:
    try:
        return ObjectId(str(x))
    except Exception:
        raise HTTPException(status_code=404, detail=what)


def _age(u: dict) -> Optional[int]:
    from app.services import home_ground
    return home_ground.age_of(u.get("date_of_birth"))


def adult(u: Optional[dict]) -> bool:
    """Known birthday, 18+, active, not banned or deleted."""
    if not u or u.get("is_active") is False or u.get("is_banned") is True or u.get("deleted_at"):
        return False
    a = _age(u)
    return a is not None and ADULT <= a < 110


def not_adult_text(u: Optional[dict], what: str) -> str:
    """Why someone can't use an adults-only part, without the words "18+" or
    "adults only" (App Review read those as adult content; Wano has none)."""
    if u and _age(u) is None:
        return f"Add your birthday in Settings to use {what}."
    return f"To keep teens safe, {what} isn't available on teen accounts."


def _ids(v) -> set:
    return {x for x in (v or []) if isinstance(x, ObjectId)}


def _blocked(a: dict, b: dict) -> bool:
    return (b["_id"] in _ids(a.get("blocked_users")) or b["_id"] in _ids(a.get("blocked_by"))
            or a["_id"] in _ids(b.get("blocked_users")) or a["_id"] in _ids(b.get("blocked_by")))


def counted_voter(u: dict, now: Optional[datetime] = None) -> bool:
    """A vote that counts in the main total: older than 7 days, with a phone."""
    now = now or _now()
    made = u.get("created_at")
    if isinstance(made, datetime):
        made = made.replace(tzinfo=None)
    old = isinstance(made, datetime) and made <= now - timedelta(days=NEW_ACCOUNT_DAYS)
    return bool(old and u.get("phone_number"))


def words(text: str) -> List[str]:
    return sorted({w for w in _WORD.findall((text or "").lower()) if w not in _STOP})


def check_text(text, words_blocked) -> str:
    """Cleaned text, or 422 with a reason the app shows."""
    from app.services import comment_guard, nudity_check
    if not isinstance(text, str):
        raise HTTPException(status_code=422, detail="Say what you'd like to see")
    t = " ".join(text.split())
    if len(t) < TEXT_MIN:
        raise HTTPException(status_code=422, detail="Say a little more about what you'd like to see")
    if len(t) > TEXT_MAX:
        raise HTTPException(status_code=422, detail=f"Keep it under {TEXT_MAX} letters")
    if comment_guard.has_link(t):
        raise HTTPException(status_code=422, detail="Requests can't have links")
    if _REFUSE_RE.search(t):
        raise HTTPException(status_code=422, detail="We can't send requests about where people live, "
                                                    "their bodies or private details")
    if comment_guard.has_blocked_word(t, words_blocked) or nudity_check.text_verdict([t])[0] != "clean":
        raise HTTPException(status_code=422, detail="That request breaks Wano's rules")
    return t


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


async def require(db):
    from app.services import creator_push
    await creator_push.require(db, SWITCH)


async def _user(db, uid) -> dict:
    u = await db.users.find_one({"_id": _oid(uid)})
    if not u or u.get("is_active") is False or u.get("is_banned") is True or u.get("deleted_at"):
        raise HTTPException(status_code=403, detail="Not allowed")
    return u


async def _take(db, key: str, cap: int, hours: float) -> bool:
    """A sliding-ish counter: at most cap in each window."""
    now = _now()
    bucket = int(now.timestamp() // (hours * 3600))
    doc = await db.show_me_limits.find_one_and_update(
        {"_id": f"{key}:{bucket}"}, {"$inc": {"n": 1}, "$setOnInsert": {"at": now}}, upsert=True,
        return_document=True)
    return (doc or {}).get("n", 1) <= cap


# ------------------------------------------------------------------ places
def _place_of(user: dict) -> Optional[dict]:
    from app.services import places
    places._ensure()
    return places._PLACES.get(places.area_of(user) or "")


def level(req: dict, now: Optional[datetime] = None) -> int:
    """0 town, 1 region, 2 country, 3 everyone; widens every WIDEN_DAYS."""
    now = now or _now()
    days = (now - req["created_at"]).total_seconds() / 86400
    return min(3, int(days // WIDEN_DAYS))


def creator_can_see(req: dict, creator: dict, now: Optional[datetime] = None) -> bool:
    """May this creator see / claim this request?"""
    if req.get("creator_id"):
        return req["creator_id"] == creator["_id"]
    from app.services import places
    places._ensure()
    target = places._PLACES.get(req.get("place_id") or "")
    if not target:
        return False
    lv = level(req, now)
    if lv >= 3:
        return True
    here = _place_of(creator)
    if not here:
        return False
    if lv == 2:
        return here["country"] == target["country"]
    if here["country"] != target["country"]:
        return False
    km = places.km_between(target, here)
    return km <= (LOCAL_KM if lv == 0 else REGION_KM)


# ------------------------------------------------------------------ output
def _city(u: dict) -> Optional[str]:
    """The asker's town name (from their picked area), never closer than a town."""
    p = _place_of(u)
    if not p:
        return None
    from app.services import home_ground as hg
    city = hg.CITY.get(p.get("city") or "")
    return city["name"] if city else p["name"]


def _target_label(req: dict, creator: Optional[dict]) -> str:
    if req.get("place_id"):
        from app.services import places
        places._ensure()
        p = places._PLACES.get(req["place_id"])
        return p["name"] if p else "a place"
    return "@" + ((creator or {}).get("username") or "creator")


def out(req: dict, me: Optional[ObjectId] = None, asker: Optional[dict] = None, creator: Optional[dict] = None,
        now: Optional[datetime] = None) -> dict:
    now = now or _now()
    from app.services import guest_safe
    named = bool(asker and req.get("show_name") and guest_safe.public_ok(asker))
    claims = [c for c in req.get("claims") or [] if c.get("at") and c["at"] > now - timedelta(hours=CLAIM_HOURS)]
    return {
        "id": str(req["_id"]), "text": req["text"], "kind": "place" if req.get("place_id") else "creator",
        "place_id": req.get("place_id"), "creator_id": str(req["creator_id"]) if req.get("creator_id") else None,
        "to": _target_label(req, creator),
        "waiting": int(req.get("votes_counted") or 0) + 1, "waiting_all": int(req.get("votes_all") or 0) + 1
        + int(req.get("web_votes") or 0),
        "asked_by": (asker.get("display_name") or asker.get("username")) if named else None,
        "asked_from": req.get("asked_from") if named else None,
        "state": "answered" if req.get("answers") else ("claimed" if claims else req.get("state", "open")),
        "answers": [str(a) for a in req.get("answers") or []],
        "mine": bool(me and req.get("asker_id") == me),
        "voted": bool(me and me in _ids(req.get("voter_ids"))),
        "claimed_by_me": bool(me and any(c.get("user_id") == me for c in claims)),
        "ask_permission": bool(_PERMISSION.search(req["text"])),
        "created_at": req["created_at"].isoformat() + "Z", "closes_at": req["expires_at"].isoformat() + "Z",
    }


def _open_q(now: Optional[datetime] = None) -> dict:
    now = now or _now()
    return {"state": "open", "expires_at": {"$gt": now}, "hidden": {"$ne": True}}


async def _with_people(db, rows: List[dict], me: Optional[ObjectId]) -> List[dict]:
    ids = {r["asker_id"] for r in rows} | {r["creator_id"] for r in rows if r.get("creator_id")}
    people = {u["_id"]: u async for u in db.users.find({"_id": {"$in": list(ids)}})} if ids else {}
    return [out(r, me, people.get(r["asker_id"]), people.get(r.get("creator_id"))) for r in rows]


# ------------------------------------------------------------------ asking
async def create(db, me_id: str, *, text, place_id: Optional[str] = None, creator_id: Optional[str] = None,
                 show_name: bool = False) -> dict:
    from app.services import comment_guard, safe_mod
    await safe_mod.ensure_can(db, me_id, "send requests")
    me = await _user(db, me_id)
    if bool(place_id) == bool(creator_id):
        raise HTTPException(status_code=422, detail="Ask a place or a creator")
    t = check_text(text, await comment_guard._blocked_words(db))
    doc = {"text": t, "words": words(t), "asker_id": me["_id"], "created_at": _now(),
           "expires_at": _now() + timedelta(days=LIFE_DAYS), "votes_counted": 0, "votes_all": 0, "web_votes": 0,
           "voter_ids": [], "claims": [], "answers": [], "reports": [], "show_name": bool(show_name),
           "asked_from": _city(me)}
    if place_id:
        from app.services import places
        p = await places.get(db, place_id)
        if not p:
            raise HTTPException(status_code=404, detail="Unknown place")
        doc["place_id"] = p["id"]
        doc["country"] = p["country"]
    else:
        c = await db.users.find_one({"_id": _oid(creator_id)})
        if not adult(c) or c.get("show_me_off") is True or _blocked(me, c) or c["_id"] == me["_id"]:
            raise HTTPException(status_code=403, detail="This creator isn't taking requests")
        doc["creator_id"] = c["_id"]
    if not await _take(db, f"ask:{me['_id']}", ASKS_PER_DAY, 24):
        raise HTTPException(status_code=429, detail=f"You can send {ASKS_PER_DAY} requests a day")
    made = me.get("created_at")
    made = made.replace(tzinfo=None) if isinstance(made, datetime) else None
    doc["state"] = "review" if not made or made > _now() - timedelta(days=NEW_ACCOUNT_DAYS) else "open"
    res = await db.show_me.insert_one(doc)
    doc["_id"] = res.inserted_id
    from app.services import adoption
    await adoption.used(db, me["_id"], "show_me")
    return {**out(doc, me["_id"], me), "in_review": doc["state"] == "review"}


async def similar(db, *, text: str = "", place_id: Optional[str] = None, creator_id: Optional[str] = None,
                  me_id: Optional[str] = None) -> List[dict]:
    """Open requests to the same place or creator, best word match first, so
    people vote instead of repeating."""
    q = _open_q()
    if place_id:
        q["place_id"] = place_id
    elif creator_id:
        q["creator_id"] = _oid(creator_id)
    else:
        raise HTTPException(status_code=422, detail="Ask a place or a creator")
    mine = set(words(text))
    rows = await db.show_me.find(q).sort("votes_counted", -1).limit(200).to_list(200)
    if mine:
        rows.sort(key=lambda r: (-len(mine & set(r.get("words") or [])), -(r.get("votes_counted") or 0)))
    return await _with_people(db, rows[:LIST_MAX], _oid(me_id) if me_id else None)


async def vote(db, me_id: str, rid: str, on_: bool = True) -> dict:
    me = await _user(db, me_id)
    req = await db.show_me.find_one({"_id": _oid(rid), **_open_q()})
    if not req:
        raise HTTPException(status_code=404, detail="This request has closed")
    if req["asker_id"] == me["_id"]:
        raise HTTPException(status_code=409, detail="It's your request")
    counts = counted_voter(me)
    if on_:
        if not await _take(db, f"vote:{me['_id']}", VOTES_PER_HOUR, 1):
            raise HTTPException(status_code=429, detail="Slow down a little")
        inc = {"votes_all": 1, **({"votes_counted": 1} if counts else {})}
        r = await db.show_me.update_one({"_id": req["_id"], "voter_ids": {"$ne": me["_id"]}},
                                        {"$addToSet": {"voter_ids": me["_id"]}, "$inc": inc})
        if r.modified_count:
            from app.services import adoption
            await adoption.used(db, me["_id"], "show_me")
    else:
        inc = {"votes_all": -1, **({"votes_counted": -1} if counts else {})}
        r = await db.show_me.update_one({"_id": req["_id"], "voter_ids": me["_id"]},
                                        {"$pull": {"voter_ids": me["_id"]}, "$inc": inc})
    req = await db.show_me.find_one({"_id": req["_id"]})
    return (await _with_people(db, [req], me["_id"]))[0] | {"changed": r.modified_count == 1}


async def web_vote(db, rid: str, who: str) -> dict:
    """A vote from the WhatsApp page, no account: one per browser key, kept apart."""
    req = await db.show_me.find_one({"_id": _oid(rid), **_open_q()})
    if not req:
        raise HTTPException(status_code=404, detail="This request has closed")
    key = hashlib.sha256(f"{rid}:{who}".encode()).hexdigest()[:32] if who else ""
    if not key or not await _take(db, f"web:{who[:64]}", WEB_VOTES_PER_HOUR, 1):
        raise HTTPException(status_code=429, detail="Too many votes from here. Try again later.")
    try:
        await db.show_me_web_votes.insert_one({"_id": key, "request_id": req["_id"], "at": _now()})
        await db.show_me.update_one({"_id": req["_id"]}, {"$inc": {"web_votes": 1}})
    except Exception:
        pass        # already voted from this browser
    req = await db.show_me.find_one({"_id": req["_id"]})
    return public(req)


async def delete_mine(db, me_id: str, rid: str) -> dict:
    r = await db.show_me.update_one({"_id": _oid(rid), "asker_id": _oid(me_id)},
                                    {"$set": {"state": "deleted", "deleted_at": _now()}})
    if not r.matched_count:
        raise HTTPException(status_code=404, detail="Not found")
    return {"deleted": True}


# ------------------------------------------------------------------ creators
async def for_creator(db, me_id: str) -> dict:
    """The creator's list: requests to them and place requests they can film,
    top 10 by counted votes. Under-18s and creators with requests off get none."""
    me = await _user(db, me_id)
    if not adult(me):
        return {"requests": [], "can_take": False, "reason": "adults_only"}
    if me.get("show_me_off") is True:
        return {"requests": [], "can_take": False, "reason": "off"}
    now = _now()
    dismissed = _ids(me.get("show_me_dismissed"))
    q = {**_open_q(now), "_id": {"$nin": list(dismissed)}, "asker_id": {"$nin": list(_ids(me.get("blocked_users")))},
         "$or": [{"creator_id": me["_id"]}, {"place_id": {"$exists": True}}]}
    rows = await db.show_me.find(q).sort("votes_counted", -1).limit(500).to_list(500)
    rows = [r for r in rows if creator_can_see(r, me, now)][:LIST_MAX]
    return {"requests": await _with_people(db, rows, me["_id"]), "can_take": True, "boost_points": 50}


async def _for_me(db, me: dict, rid: str) -> dict:
    req = await db.show_me.find_one({"_id": _oid(rid), **_open_q()})
    if not req or not creator_can_see(req, me):
        raise HTTPException(status_code=404, detail="This request has closed")
    return req


async def claim(db, me_id: str, rid: str) -> dict:
    """"I'll film this". A claim lapses after 72 hours; several creators may claim."""
    from app.services import safe_mod
    await safe_mod.ensure_can(db, me_id, "take requests")
    me = await _user(db, me_id)
    if not adult(me) or me.get("show_me_off") is True:
        raise HTTPException(status_code=403, detail="Turn on requests in Settings to film them" if adult(me)
                            else not_adult_text(me, "filming requests"))
    req = await _for_me(db, me, rid)
    now = _now()
    await db.show_me.update_one({"_id": req["_id"]}, {"$pull": {"claims": {"user_id": me["_id"]}}})
    await db.show_me.update_one({"_id": req["_id"]}, {"$push": {"claims": {"user_id": me["_id"], "at": now}}})
    req = await db.show_me.find_one({"_id": req["_id"]})
    return (await _with_people(db, [req], me["_id"]))[0]


async def dismiss(db, me_id: str, rid: str) -> dict:
    """"Not for me": hidden from this creator; a request to them closes."""
    me = await _user(db, me_id)
    oid = _oid(rid)
    await db.users.update_one({"_id": me["_id"]}, {"$addToSet": {"show_me_dismissed": oid}})
    await db.show_me.update_one({"_id": oid, "creator_id": me["_id"]}, {"$set": {"state": "declined"}})
    return {"dismissed": True}


async def report(db, me_id: str, rid: str, reason: str) -> dict:
    me = await _user(db, me_id)
    oid = _oid(rid)
    r = await db.show_me.update_one({"_id": oid, "reports.user_id": {"$ne": me["_id"]}},
                                    {"$push": {"reports": {"user_id": me["_id"], "reason": reason[:40], "at": _now()}}})
    req = await db.show_me.find_one({"_id": oid})
    if not req:
        raise HTTPException(status_code=404, detail="Not found")
    if r.modified_count and (len(req.get("reports") or []) >= REPORTS_TO_HIDE or req.get("creator_id") == me["_id"]):
        await db.show_me.update_one({"_id": oid}, {"$set": {"hidden": True}})
    if req.get("creator_id") == me["_id"]:
        await db.users.update_one({"_id": me["_id"]}, {"$addToSet": {"show_me_dismissed": oid}})
    return {"reported": True}


async def answer(db, me_id: str, rid: str, video_id: str) -> dict:
    """Link my public post as an answer and tell everyone who asked or voted."""
    me = await _user(db, me_id)
    if not adult(me):
        raise HTTPException(status_code=403, detail=not_adult_text(me, "answering requests"))
    req = await db.show_me.find_one({"_id": _oid(rid), "state": {"$in": ["open", "answered"]},
                                     "hidden": {"$ne": True}})
    if not req or not creator_can_see(req, me):
        raise HTTPException(status_code=404, detail="This request has closed")
    from app.services.creators import _showable
    v = await db.videos.find_one({"_id": _oid(video_id), "creator_id": me["_id"], **_showable(),
                                  "moderation.state": {"$nin": ["held", "removed"]}})
    if not v:
        raise HTTPException(status_code=404, detail="Post not found")
    first = v["_id"] not in set(req.get("answers") or [])
    await db.show_me.update_one({"_id": req["_id"]}, {"$addToSet": {"answers": v["_id"]},
                                                      "$set": {"answered_at": req.get("answered_at") or _now()}})
    asker = await db.users.find_one({"_id": req["asker_id"]}) or {}
    info = out(req, None, asker)
    banner = {"request_id": str(req["_id"]), "text": req["text"], "asked_from": info["asked_from"],
              "asked_by": info["asked_by"], "waiting": info["waiting_all"]}
    await db.videos.update_one({"_id": v["_id"]}, {"$set": {"show_me": banner}})
    if first:
        people = [req["asker_id"]] + list(_ids(req.get("voter_ids")))
        now = _now()
        await db.show_me_answers.insert_many([{"user_id": u, "request_id": req["_id"], "video_id": v["_id"],
                                               "creator_id": me["_id"], "at": now, "seen": False} for u in people])
        await _push(db, people, me, req)
    return {"answered": True, "told": len(_ids(req.get("voter_ids"))) + 1 if first else 0, "banner": banner}


async def _push(db, people: List[ObjectId], creator: dict, req: dict):
    from app.services import growth_notifications as g
    name = "@" + (creator.get("username") or "creator")
    async for u in db.users.find({"_id": {"$in": people}}, {"expo_push_tokens": 1, "notification_prefs": 1}):
        prefs = u.get("notification_prefs") if isinstance(u.get("notification_prefs"), dict) else {}
        if prefs.get("show_me") is False:
            continue
        for t in g._tokens(u):
            try:
                await g._send_one(t, f"{name} filmed “{req['text'][:80]}”", {"type": "show_me_answer",
                                  "request_id": str(req["_id"])}, "Your Show me was filmed")
            except Exception:
                logger.warning("show me push failed")


async def settings(db, me_id: str, allow_requests: Optional[bool] = None, show_name: Optional[bool] = None) -> dict:
    s = {}
    if allow_requests is not None:
        s["show_me_off"] = not allow_requests
    if show_name is not None:
        s["show_me_show_name"] = bool(show_name)
    if s:
        await db.users.update_one({"_id": _oid(me_id)}, {"$set": s})
    u = await db.users.find_one({"_id": _oid(me_id)}, {"show_me_off": 1, "show_me_show_name": 1}) or {}
    return {"allow_requests": u.get("show_me_off") is not True, "show_name": u.get("show_me_show_name") is True}


# ------------------------------------------------------------------ askers
async def my_answers(db, me_id: str) -> dict:
    """The "Your answers" row and the banner: unseen first, newest first."""
    me = _oid(me_id)
    rows = await db.show_me_answers.find({"user_id": me}).sort([("seen", 1), ("at", -1)]).limit(20).to_list(20)
    reqs = {r["_id"]: r async for r in db.show_me.find({"_id": {"$in": [x["request_id"] for x in rows]}})}
    from app.services.creators import _showable
    live = {v["_id"] async for v in db.videos.find({"_id": {"$in": [x["video_id"] for x in rows]}, **_showable()},
                                                   {"_id": 1})}
    items = [{"video_id": str(x["video_id"]), "request_id": str(x["request_id"]), "seen": bool(x.get("seen")),
              "text": reqs.get(x["request_id"], {}).get("text", ""), "at": x["at"].isoformat() + "Z"}
             for x in rows if x["video_id"] in live]
    return {"answers": items, "unseen": sum(1 for i in items if not i["seen"])}


async def seen(db, me_id: str, video_id: str) -> dict:
    await db.show_me_answers.update_many({"user_id": _oid(me_id), "video_id": _oid(video_id)}, {"$set": {"seen": True}})
    return {"ok": True}


async def mine(db, me_id: str) -> List[dict]:
    me = _oid(me_id)
    rows = await db.show_me.find({"asker_id": me, "state": {"$ne": "deleted"}}).sort("created_at", -1).limit(30) \
        .to_list(30)
    return await _with_people(db, rows, me)


# ------------------------------------------------------------------ public page
def public(req: dict) -> dict:
    """What the WhatsApp page shows: no names, no ids of people."""
    return {"id": str(req["_id"]), "text": req["text"], "to": _target_label(req, None) if req.get("place_id") else "a creator",
            "waiting": int(req.get("votes_all") or 0) + int(req.get("web_votes") or 0) + 1,
            "open": req.get("state") == "open" and req["expires_at"] > _now() and not req.get("hidden"),
            "answers": [str(a) for a in req.get("answers") or []]}


async def public_get(db, rid: str) -> dict:
    req = await db.show_me.find_one({"_id": _oid(rid), "state": {"$in": ["open", "answered"]}, "hidden": {"$ne": True}})
    if not req:
        raise HTTPException(status_code=404, detail="Not found")
    return public(req)


# ------------------------------------------------------------------ admin
async def admin_view(db) -> dict:
    now = _now()
    since = now - timedelta(days=28)
    rows = await db.show_me.find({"created_at": {"$gte": since}, "state": {"$ne": "deleted"}}).to_list(5000)
    by_place: dict = {}
    for r in rows:
        k = r.get("place_id") or "creator"
        g = by_place.setdefault(k, {"requests": 0, "answered": 0})
        g["requests"] += 1
        g["answered"] += 1 if r.get("answers") else 0
    week = [r for r in rows if r["created_at"] <= now - timedelta(days=7)]
    fast = [r for r in week if r.get("answered_at") and r["answered_at"] - r["created_at"] <= timedelta(days=7)]
    review = await db.show_me.find({"$or": [{"state": "review"}, {"hidden": True, "state": "open"},
                                            {"reports.0": {"$exists": True}, "state": "open"}]}) \
        .sort("created_at", -1).limit(100).to_list(100)
    push_ok = await db.users.count_documents({"expo_push_tokens.0": {"$exists": True}, "is_active": True})
    active = await db.users.count_documents({"is_active": True})
    return {"requests_28d": len(rows), "answered_in_7d_pct": round(100 * len(fast) / len(week)) if week else None,
            "by_place": by_place, "review": await _with_people(db, review, None),
            "review_ids": [str(r["_id"]) for r in review],
            "push_allowed": push_ok, "accounts": active}


async def admin_decide(db, rid: str, action: str) -> dict:
    if action not in ("approve", "remove"):
        raise HTTPException(status_code=422, detail="approve or remove")
    s = {"state": "open", "hidden": False} if action == "approve" else {"state": "removed"}
    r = await db.show_me.update_one({"_id": _oid(rid)}, {"$set": s})
    if not r.matched_count:
        raise HTTPException(status_code=404, detail="Not found")
    return {"ok": True}


async def ensure_indexes(db):
    try:
        await db.show_me.create_index([("place_id", 1), ("state", 1), ("votes_counted", -1)])
        await db.show_me.create_index([("creator_id", 1), ("state", 1), ("votes_counted", -1)])
        await db.show_me.create_index([("asker_id", 1), ("created_at", -1)])
        await db.show_me_answers.create_index([("user_id", 1), ("seen", 1), ("at", -1)])
        await db.show_me_limits.create_index("at", expireAfterSeconds=3 * 86400)
    except Exception:
        logger.warning("show_me indexes not made")
