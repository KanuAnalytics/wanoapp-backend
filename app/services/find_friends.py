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
from typing import List

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "find_friends"
SALT = "wano-contacts-v1:"
MATCH_MAX = 3000
MATCHES_PER_DAY = 5
INVITE_POINTS = 20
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
    return {"code": code, "link": f"{_base()}/invite/{code}", "points": INVITE_POINTS}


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
    if not r.modified_count or same_phone:
        return {"counted": False}
    month = _now().strftime("%Y-%m")
    n = await db.invites.count_documents({"inviter": inviter["_id"], "month": month})
    await db.invites.insert_one({"inviter": inviter["_id"], "joined": me["_id"], "month": month, "at": _now(),
                                 "points": INVITE_POINTS if n < INVITES_PER_MONTH else 0})
    if n < INVITES_PER_MONTH:
        from app.services import points
        if await points._ledger(db, f"invite:{me['_id']}", inviter["_id"], "invite", INVITE_POINTS, _now()):
            await points._wallet(db, inviter["_id"], INVITE_POINTS)
    return {"counted": True}
