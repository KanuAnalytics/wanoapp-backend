"""Find friends and invites (app 2.3.75, Dec 2026). Behind "find_friends", off.

- Matching: the phone turns each contact's number into +E.164, then into
  sha256("wano-contacts-v1:" + number), and sends only those scrambled values
  (at most MATCH_MAX). The server compares them with the same scramble of each
  account's phone number (users.phone_hash, filled in as numbers are seen) and
  returns the matching accounts. The values are never stored or logged.
- Only accounts people may find appear: active, not banned, 16+ with a known
  birthday (the public rule), not blocked either way, and not anyone who turned
  "Let people with my number find me" off (users.findable_by_phone False).
  Under-16s can use it but are never shown.
- Invites: a link with the inviter's code. When someone new (account under 7
  days old) says who invited them, the inviter gets INVITE_POINTS boost points,
  at most INVITES_PER_MONTH a month. Points only, never cash.
"""

import hashlib
import re
import secrets
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "find_friends"
SALT = "wano-contacts-v1:"
MATCH_MAX = 3000
MATCHES_PER_DAY = 5
INVITE_POINTS = 20
# "invite_posted" switch (app 2.3.82): the inviter's points come only once the
# friend has posted a video that real people watched: POSTED_VIEWS counted views
# (once per viewer, never the friend's or the inviter's own) within POSTED_DAYS
# of joining. Worth more, since it's a real new creator: POSTED_POINTS.
POSTED_SWITCH = "invite_posted"
FAN_SWITCH = "fan_link"
FAN_BADGE = 100
POSTED_VIEWS = 10
POSTED_DAYS = 30
POSTED_POINTS = 50
INVITES_PER_MONTH = 20
NEW_DAYS = 7
_HEX = re.compile(r"^[0-9a-f]{64}$")


def scramble(e164: str) -> str:
    return hashlib.sha256((SALT + e164).encode()).hexdigest()


def _now() -> datetime:
    return datetime.utcnow()


async def require(db):
    from app.services import creator_push
    await creator_push.require(db, SWITCH)


async def fill_hashes(db, limit: int = 5000) -> int:
    """Give accounts with a phone number their scramble (idempotent)."""
    n = 0
    async for u in db.users.find({"phone_number": {"$type": "string", "$regex": r"^\+\d{8,15}$"},
                                  "phone_hash": {"$exists": False}}, {"phone_number": 1}).limit(limit):
        await db.users.update_one({"_id": u["_id"]}, {"$set": {"phone_hash": scramble(u["phone_number"])}})
        n += 1
    return n


def _ids(v) -> set:
    return {x for x in (v or []) if isinstance(x, ObjectId)}


async def _take(db, key: str, cap: int, hours: int) -> bool:
    bucket = int(_now().timestamp() // (hours * 3600))
    doc = await db.show_me_limits.find_one_and_update({"_id": f"ff:{key}:{bucket}"},
                                                      {"$inc": {"n": 1}, "$setOnInsert": {"at": _now()}},
                                                      upsert=True, return_document=True)
    return (doc or {}).get("n", 1) <= cap


async def match(db, me_id: str, hashes) -> dict:
    if not isinstance(hashes, list) or len(hashes) > MATCH_MAX:
        raise HTTPException(status_code=422, detail=f"Send up to {MATCH_MAX} contacts")
    wanted = list({h for h in hashes if isinstance(h, str) and _HEX.match(h)})
    me = await db.users.find_one({"_id": ObjectId(me_id)})
    if not me:
        raise HTTPException(status_code=403, detail="Not allowed")
    if not await _take(db, str(me["_id"]), MATCHES_PER_DAY, 24):
        raise HTTPException(status_code=429, detail="Try again tomorrow")
    await fill_hashes(db)
    from app.services import guest_safe
    rows = await db.users.find({"phone_hash": {"$in": wanted}, "_id": {"$ne": me["_id"]},
                                "findable_by_phone": {"$ne": False}, **guest_safe.public_filter()},
                               {"username": 1, "display_name": 1, "profile_picture": 1, "date_of_birth": 1,
                                "is_active": 1, "is_banned": 1, "deleted_at": 1, "blocked_users": 1,
                                "blocked_by": 1, "followers": 1}).limit(500).to_list(500)
    mine_blocked = _ids(me.get("blocked_users")) | _ids(me.get("blocked_by"))
    following = _ids(me.get("following"))
    people = []
    for u in rows:
        if not guest_safe.public_ok(u) or u["_id"] in mine_blocked or me["_id"] in _ids(u.get("blocked_users")):
            continue
        people.append({"id": str(u["_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
                       "profile_picture": u.get("profile_picture"), "following": u["_id"] in following})
    latest = await _latest(db, [ObjectId(p["id"]) for p in people])
    for p in people:
        p["latest"] = latest.get(p["id"])
    from app.services import adoption
    await adoption.used(db, me["_id"], "find_friends")
    return {"people": people, "count": len(people)}


async def _latest(db, ids: List[ObjectId]) -> dict:
    """Each person's newest public post and how many they posted this week."""
    if not ids:
        return {}
    from app.services.creators import _showable
    week = _now() - timedelta(days=7)
    out = {}
    async for r in db.videos.aggregate([
            {"$match": {"creator_id": {"$in": ids}, **_showable(), "moderation.state": {"$nin": ["held", "removed"]}}},
            {"$sort": {"created_at": -1}},
            {"$group": {"_id": "$creator_id", "video_id": {"$first": "$_id"}, "thumb": {"$first": "$urls.thumbnail"},
                        "at": {"$first": "$created_at"},
                        "week": {"$sum": {"$cond": [{"$gte": ["$created_at", week]}, 1, 0]}}}}]):
        at = r.get("at")
        out[str(r["_id"])] = {"video_id": str(r["video_id"]), "thumbnail": r.get("thumb"), "this_week": r["week"],
                              "at": at.isoformat() if isinstance(at, datetime) else None}
    return out


async def settings(db, me_id: str, findable=None) -> dict:
    if findable is not None:
        await db.users.update_one({"_id": ObjectId(me_id)}, {"$set": {"findable_by_phone": bool(findable)}})
    u = await db.users.find_one({"_id": ObjectId(me_id)}, {"findable_by_phone": 1}) or {}
    return {"findable": u.get("findable_by_phone") is not False}


async def invite_code(db, me_id: str) -> dict:
    u = await db.users.find_one({"_id": ObjectId(me_id)}, {"invite_code": 1})
    code = (u or {}).get("invite_code")
    if not code:
        code = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8))
        await db.users.update_one({"_id": ObjectId(me_id), "invite_code": {"$exists": False}},
                                  {"$set": {"invite_code": code}})
        code = (await db.users.find_one({"_id": ObjectId(me_id)}, {"invite_code": 1}))["invite_code"]
    from app.routes.share import _base
    from app.services import creator_push
    out = {"code": code, "link": f"{_base()}/invite/{code}", "points": INVITE_POINTS}
    if await creator_push.on(db, POSTED_SWITCH):
        out.update({"points": POSTED_POINTS, "when": "posted"})
    if await creator_push.on(db, FAN_SWITCH):
        # "fan_link": the same code as a "Follow me on Wano" link for a creator's TikTok/Instagram bio.
        out["fan_link"] = f"{_base()}/invite/{code}?fan=1"
        out.update(await fan_stats(db, me_id))
    return out


async def fan_stats(db, me_id: str) -> dict:
    """Fans who joined through the link; "real" ones have a phone number (throwaway accounts don't count)."""
    joined = [i["joined"] async for i in db.invites.find({"inviter": ObjectId(me_id)}, {"joined": 1}).limit(20000)]
    real = await db.users.count_documents({"_id": {"$in": joined}, "phone_number": {"$nin": [None, ""]},
                                           "is_active": {"$ne": False}}) if joined else 0
    return {"fans_joined": len(joined), "fans_real": real, "fan_badge_at": FAN_BADGE, "fan_badge": real >= FAN_BADGE}


async def _follow(db, me: ObjectId, target: ObjectId) -> bool:
    """Follow without the push (the inviter already gets "joined through your link")."""
    r = await db.users.update_one({"_id": me, "following": {"$ne": target}},
                                  {"$addToSet": {"following": target}, "$inc": {"following_count": 1}})
    if not getattr(r, "modified_count", 0):
        return False
    await db.users.update_one({"_id": target, "followers": {"$ne": me}},
                              {"$addToSet": {"followers": me}, "$inc": {"followers_count": 1}})
    return True


async def joined(db, me_id: str, code: str) -> dict:
    """A new account names who invited it. Once, within 7 days of joining."""
    me = await db.users.find_one({"_id": ObjectId(me_id)})
    made = (me or {}).get("created_at")
    made = made.replace(tzinfo=None) if isinstance(made, datetime) else None
    if not me or not made or made < _now() - timedelta(days=NEW_DAYS) or me.get("invited_by"):
        return {"counted": False}
    inviter = await db.users.find_one({"invite_code": code if isinstance(code, str) else ""})
    if not inviter or inviter["_id"] == me["_id"] or inviter.get("is_banned") is True:
        return {"counted": False}
    same_phone = me.get("phone_hash") and me.get("phone_hash") == inviter.get("phone_hash")
    r = await db.users.update_one({"_id": me["_id"], "invited_by": {"$exists": False}},
                                  {"$set": {"invited_by": inviter["_id"]}})
    from app.services import creator_push
    if r.modified_count and await creator_push.on(db, FAN_SWITCH):
        # fan_link: whoever joins through someone's link follows them (a creator's fans arrive following).
        await _follow(db, me["_id"], inviter["_id"])
    if not r.modified_count or same_phone:
        return {"counted": False}
    month = _now().strftime("%Y-%m")
    n = await db.invites.count_documents({"inviter": inviter["_id"], "month": month})
    from app.services import creator_push
    if await creator_push.on(db, POSTED_SWITCH):
        # "invite_posted": the points wait until the friend's first post has real
        # viewers (settle_invites), so making empty accounts earns nothing.
        await db.invites.insert_one({"inviter": inviter["_id"], "joined": me["_id"], "month": month, "at": _now(),
                                     "points": 0, "state": "waiting" if n < INVITES_PER_MONTH else "over_cap"})
        return {"counted": True, "waiting": True}
    await db.invites.insert_one({"inviter": inviter["_id"], "joined": me["_id"], "month": month, "at": _now(),
                                 "points": INVITE_POINTS if n < INVITES_PER_MONTH else 0})
    if n < INVITES_PER_MONTH:
        from app.services import points
        if await points._ledger(db, f"invite:{me['_id']}", inviter["_id"], "invite", INVITE_POINTS, _now()):
            await points._wallet(db, inviter["_id"], INVITE_POINTS)
    return {"counted": True}


async def settle_invites(db, now: Optional[datetime] = None) -> dict:
    """"invite_posted": pay the waiting invites whose friend has posted a watched video."""
    from app.services import creator_push, points
    from app.services.creators import _num, _showable
    out = {"checked": 0, "paid": 0, "expired": 0}
    if not await creator_push.on(db, POSTED_SWITCH):
        return out
    now = now or _now()
    async for inv in db.invites.find({"state": "waiting"}).limit(500):
        out["checked"] += 1
        if inv.get("at") and inv["at"] < now - timedelta(days=POSTED_DAYS):
            await db.invites.update_one({"_id": inv["_id"], "state": "waiting"}, {"$set": {"state": "expired"}})
            out["expired"] += 1
            continue
        friend = await db.users.find_one({"_id": inv.get("joined"), "is_active": {"$ne": False},
                                          "is_banned": {"$ne": True}}, {"username": 1})
        if not friend:
            continue
        vids = [v["_id"] async for v in db.videos.find(
            {"creator_id": friend["_id"], **_showable(), "moderation.state": {"$nin": ["held", "removed"]}},
            {"_id": 1}).limit(20)]
        if not vids:
            continue
        best = 0.0
        async for r in db.video_reach.find({"_id": {"$in": vids}}, {"views": 1}):
            best = max(best, _num(r.get("views")))
        if best < POSTED_VIEWS:
            continue
        claimed = await db.invites.update_one({"_id": inv["_id"], "state": "waiting"},
                                              {"$set": {"state": "paid", "points": POSTED_POINTS, "paid_at": now}})
        if not claimed.modified_count:
            continue
        if await points._ledger(db, f"invite:{friend['_id']}", inv["inviter"], "invite", POSTED_POINTS, now):
            await points._wallet(db, inv["inviter"], POSTED_POINTS)
        out["paid"] += 1
        from app.services import growth_notifications as g
        u = await db.users.find_one({"_id": inv["inviter"]}, {"expo_push_tokens": 1})
        for tok in g._tokens(u or {}):
            try:
                await g._send_one(tok, f"@{friend.get('username') or 'Your friend'} posted a video people watched. "
                                       f"You got {POSTED_POINTS} points for a boost.",
                                  {"type": "invite_paid", "screen": "points"}, "Your invite paid off")
            except Exception:
                pass
    return out
