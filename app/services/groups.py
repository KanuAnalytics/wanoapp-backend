"""Community groups (app 2.3.75, Dec 2026). Behind the "groups" switch, OFF
until a Ugandan lawyer has reviewed them.

- Adults only: a known birthday of 18+ to create, join, read or appear in one.
  Under-18s and people without a birthday get 403 everywhere here.
- Up to MAX_MEMBERS people. Members see each other's Wano name, never a phone
  number. Text, voice notes (1 s to 2 min) and Wano posts.
- Join: each group's own admins decide (Dec 2026, like WhatsApp's "Approve new
  participants", but on by default because Wano groups can be found by strangers):
  "approve" (the default) means admins accept or decline everyone who asks,
  including people arriving by the invite link, unless the admins turn on
  "link joins directly" (link_direct). "open" lets any adult join at once.
  Requests nobody answers expire after PENDING_DAYS. An invite link can be
  stopped or replaced at any time.
- Admins can add people directly, like adding contacts on WhatsApp, only if
  that person allows it (users.groups_add: "following" = people they follow,
  the default; "anyone"; "nobody"), at most ADDS_PER_DAY a day.
- Admin tools: approve, remove, ban, make admin, mute someone for 24 hours,
  delete a message, admins-only posting, links off, stop the invite link.
- Scam shield: messages asking for money, mobile money, "investments",
  prizes, loans, or carrying phone numbers are shown to others with a red
  warning and a one-tap Report. People in a group less than NEW_MEMBER_HOURS
  can't post links or phone numbers at all. SCAM_STRIKES flagged messages in a
  day mutes the sender in that group for 24 hours and tells Wano staff.
- Reports go to Admin > Groups. REPORTS_TO_HIDE reports hide a message.
- Directory: listed groups by name, town or topic, with how many Wano posts
  were shared today and the latest as the cover.
- The WhatsApp page (/g/<code>) shows the group's name, size, admin's welcome
  and this week's shared Wano posts; never a message or a member list.
- Verified badge: only Wano staff set it (Admin).
"""

import asyncio
import logging
import re
import secrets
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException

logger = logging.getLogger(__name__)

SWITCH = "groups"
MAX_MEMBERS = 256
NAME_MIN, NAME_MAX, ABOUT_MAX, TEXT_MAX = 3, 60, 500, 2000
OWNED_MAX = 10
CREATE_PER_DAY = 3
SEND_PER_MINUTE = 20
NEW_MEMBER_HOURS = 24
SCAM_STRIKES = 3
REPORTS_TO_HIDE = 3
MUTE_HOURS = 24
PUSH_GAP_SECONDS = 300
PENDING_DAYS = 7
ADDS_PER_DAY = 30
ADD_WHO = ("following", "anyone", "nobody")
TOPICS = ("town", "home_abroad", "football", "music", "church", "business", "school_alumni", "family", "creators",
          "other")
ROLES = ("owner", "admin", "member")

_PHONE = re.compile(r"(?:\+|\b0)\d[\d\s\-]{7,14}\d")
_SCAM = re.compile(
    r"\b(?:send (?:me )?(?:money|cash|airtime)|mobile money|momo|airtel money|m-?pesa|western union|moneygram|"
    r"double (?:your|ur) (?:money|cash)|invest(?:ment)? (?:plan|opportunity)|forex|bitcoin|crypto (?:profit|signals?)|"
    r"guaranteed (?:profit|returns?)|you (?:have )?won|claim (?:your )?prize|lottery|jackpot|quick loan|"
    r"loan (?:approved|offer)|registration fee|processing fee|pay (?:a )?fee|work from home and earn|"
    r"earn \$?\d+ (?:daily|per day|a day)|whatsapp me on|inbox me for|dm me for (?:money|loan|job)|"
    r"visa (?:sponsorship|agent)|job abroad|send your (?:pin|password|code)|verification code)\b", re.I)


def _now() -> datetime:
    return datetime.utcnow()


def _oid(x, what="Not found") -> ObjectId:
    try:
        return ObjectId(str(x))
    except Exception:
        raise HTTPException(status_code=404, detail=what)


# "groups_staff" (2.3.76, off): while "groups" is off, Wano's staff accounts
# can use groups in the live app to try them; everyone else still gets 404.
STAFF_SWITCH = "groups_staff"


async def require(db, me_id=None):
    from app.services import creator_push, staff
    if await creator_push.on(db, SWITCH):
        return
    if me_id and ObjectId.is_valid(str(me_id)) and await creator_push.on(db, STAFF_SWITCH):
        u = await db.users.find_one({"_id": ObjectId(str(me_id))}, {"staff_role": 1, "user_type": 1, "is_active": 1})
        if u and u.get("is_active") is not False and staff.is_staff(u):
            return
    raise HTTPException(status_code=404, detail="Not found")


def _ids(v) -> set:
    return {x for x in (v or []) if isinstance(x, ObjectId)}


async def _adult(db, uid) -> dict:
    from app.services import show_me
    u = await db.users.find_one({"_id": _oid(uid)})
    if not show_me.adult(u):
        raise HTTPException(status_code=403, detail=show_me.not_adult_text(u, "Groups"))
    if u.get("groups_paused"):  # "may be under 18" reports (groups_plus), until Wano's team looks
        from app.services import groups_plus
        raise HTTPException(status_code=403, detail=groups_plus.PAUSED_TEXT)
    return u


def scam_reason(text: str) -> Optional[str]:
    if not text:
        return None
    if _SCAM.search(text):
        return "money"
    if _PHONE.search(text):
        return "phone"
    return None


def _clean(text, limit: int, what: str, minimum: int = 1) -> str:
    if not isinstance(text, str):
        raise HTTPException(status_code=422, detail=f"Add a {what}")
    t = " ".join(text.split()) if what != "message" else text.strip()
    if len(t) < minimum:
        raise HTTPException(status_code=422, detail=f"Add a {what}")
    if len(t) > limit:
        raise HTTPException(status_code=422, detail=f"Keep the {what} under {limit} letters")
    return t


async def _take(db, key: str, cap: int, seconds: int) -> bool:
    bucket = int(_now().timestamp() // seconds)
    doc = await db.show_me_limits.find_one_and_update({"_id": f"g:{key}:{bucket}"},
                                                      {"$inc": {"n": 1}, "$setOnInsert": {"at": _now()}},
                                                      upsert=True, return_document=True)
    return (doc or {}).get("n", 1) <= cap


def _code() -> str:
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10))


async def _words(db) -> List[str]:
    from app.services import comment_guard
    return await comment_guard._blocked_words(db)


# ------------------------------------------------------------------ groups
def _group_out(g: dict, me_member: Optional[dict] = None) -> dict:
    from app.services import places
    places._ensure()
    p = places._PLACES.get(g.get("place_id") or "")
    return {"id": str(g["_id"]), "name": g["name"], "about": g.get("about") or "", "topic": g.get("topic"),
            "place": places.out(p) if p else None, "members": int(g.get("members_count") or 0),
            "verified": bool(g.get("verified")), "join_mode": g.get("join_mode", "open"),
            "listed": bool(g.get("listed", True)), "admins_only_post": bool(g.get("admins_only_post")),
            "links_off": bool(g.get("links_off")), "link_direct": bool(g.get("link_direct")),
            "role": (me_member or {}).get("role") if (me_member or {}).get("state") == "member" else None,
            "pending": (me_member or {}).get("state") == "pending",
            "muted": (me_member or {}).get("notify", "all"), "full": int(g.get("members_count") or 0) >= MAX_MEMBERS,
            # 2.3.76: the group's own picture (admins set it; Wano's nudity check looks at it like a profile picture)
            "photo": g.get("photo") if isinstance(g.get("photo"), str) else None,
            # 2.3.77 (groups_plus): slow mode, the group's rules for the Hello card
            "slow_seconds": int(g.get("slow_seconds") or 0), "rules": _rules(g),
            "hello_needed": (me_member or {}).get("state") == "member" and (me_member or {}).get("role") == "member"
                            and not (me_member or {}).get("hello_ok")}


def _rules(g: dict) -> List[str]:
    from app.services import groups_plus
    return groups_plus.rules_of(g)


async def _group(db, gid) -> dict:
    g = await db.groups.find_one({"_id": _oid(gid), "state": "active"})
    if not g:
        raise HTTPException(status_code=404, detail="This group isn't available")
    return g


async def _member(db, g: dict, uid: ObjectId) -> Optional[dict]:
    return await db.group_members.find_one({"_id": f"{g['_id']}:{uid}"})


async def _need(db, gid, me_id, admin: bool = False):
    me = await _adult(db, me_id)
    g = await _group(db, gid)
    m = await _member(db, g, me["_id"])
    if not m or m.get("state") != "member":
        raise HTTPException(status_code=403, detail="Join the group first")
    if admin and m.get("role") not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only group admins can do that")
    return me, g, m


async def create(db, me_id: str, *, name, about="", topic="other", place_id=None, join_mode="approve",
                 listed=True) -> dict:
    from app.services import comment_guard, safe_mod
    await safe_mod.ensure_can(db, me_id, "create groups")
    me = await _adult(db, me_id)
    n = _clean(name, NAME_MAX, "name", NAME_MIN)
    a = _clean(about or " ", ABOUT_MAX, "description", 0) if about else ""
    words = await _words(db)
    if comment_guard.has_blocked_word(f"{n} {a}", words) or comment_guard.has_link(n) or scam_reason(n):
        raise HTTPException(status_code=422, detail="That name breaks Wano's rules")
    if topic not in TOPICS or join_mode not in ("open", "approve"):
        raise HTTPException(status_code=422, detail="Pick a topic and who can join")
    if place_id:
        from app.services import places
        if not await places.get(db, place_id):
            raise HTTPException(status_code=404, detail="Unknown place")
    if await db.groups.count_documents({"owner_id": me["_id"], "state": "active"}) >= OWNED_MAX:
        raise HTTPException(status_code=409, detail=f"You can run up to {OWNED_MAX} groups")
    if not await _take(db, f"create:{me['_id']}", CREATE_PER_DAY, 86400):
        raise HTTPException(status_code=429, detail=f"You can start {CREATE_PER_DAY} groups a day")
    now = _now()
    g = {"name": n, "about": a, "topic": topic, "place_id": place_id, "join_mode": join_mode, "listed": bool(listed),
         "owner_id": me["_id"], "members_count": 1, "created_at": now, "state": "active", "verified": False,
         "invite_code": _code(), "invite_on": True, "admins_only_post": False, "links_off": False,
         "name_lower": n.lower()}
    res = await db.groups.insert_one(g)
    g["_id"] = res.inserted_id
    m = {"_id": f"{g['_id']}:{me['_id']}", "group_id": g["_id"], "user_id": me["_id"], "role": "owner",
         "state": "member", "joined_at": now, "notify": "all", "last_read": now}
    await db.group_members.insert_one(m)
    from app.services import adoption
    await adoption.used(db, me["_id"], "groups")
    return {**_group_out(g, m), "invite_link": _link(g)}


def _link(g: dict) -> Optional[str]:
    if not g.get("invite_on"):
        return None
    from app.routes.share import _base
    return f"{_base()}/g/{g['invite_code']}"


async def update(db, me_id: str, gid: str, **changes) -> dict:
    me, g, m = await _need(db, gid, me_id, admin=True)
    s = {}
    from app.services import comment_guard
    if changes.get("name") is not None:
        s["name"] = _clean(changes["name"], NAME_MAX, "name", NAME_MIN)
        s["name_lower"] = s["name"].lower()
        if comment_guard.has_blocked_word(s["name"], await _words(db)) or scam_reason(s["name"]):
            raise HTTPException(status_code=422, detail="That name breaks Wano's rules")
    if changes.get("about") is not None:
        s["about"] = _clean(changes["about"], ABOUT_MAX, "description", 0)
    for k in ("admins_only_post", "links_off", "listed", "invite_on", "link_direct"):
        if changes.get(k) is not None:
            s[k] = bool(changes[k])
    if changes.get("join_mode") is not None:
        if changes["join_mode"] not in ("open", "approve"):
            raise HTTPException(status_code=422, detail="open or approve")
        s["join_mode"] = changes["join_mode"]
    if changes.get("new_invite"):
        s["invite_code"], s["invite_on"] = _code(), True
    from app.services import groups_plus
    if changes.get("slow_seconds") is not None:
        if changes["slow_seconds"] not in groups_plus.SLOW_CHOICES:
            raise HTTPException(status_code=422, detail="Slow mode is off, 30 seconds, 5 minutes or 1 hour")
        s["slow_seconds"] = int(changes["slow_seconds"])
    if changes.get("rules") is not None:
        s["rules"] = groups_plus.clean_rules(changes["rules"])
        if comment_guard.has_blocked_word(" ".join(s["rules"]), await _words(db)):
            raise HTTPException(status_code=422, detail="That rule breaks Wano's rules")
    unset = {}
    photo = changes.get("photo")
    if photo is not None:
        from app.services import nudity_check
        if photo == "":
            unset = {"photo": ""}
        elif not nudity_check.allowed(photo):
            raise HTTPException(status_code=422, detail="Use a photo uploaded from the Wano app")
        else:
            s.update({"photo": photo, "photo_by": me["_id"], "photo_at": _now()})
    if s or unset:
        await db.groups.update_one({"_id": g["_id"]}, {**({"$set": s} if s else {}), **({"$unset": unset} if unset else {})})
    if s.get("photo"):
        _check_photo_soon(db, g["_id"], s["photo"])
    g = await _group(db, gid)
    return {**_group_out(g, m), "invite_link": _link(g)}


def _check_photo_soon(db, gid: ObjectId, url: str) -> None:
    import asyncio
    try:
        asyncio.get_running_loop().create_task(check_photo(db, gid, url))
    except RuntimeError:
        pass


async def check_photo(db, gid: ObjectId, url: str) -> str:
    """Wano's nudity check on a new group photo, like a profile picture: with
    "nudity_check" on it looks; with "nudity_hold" on too, a clear nude photo
    is taken down at once (kept as photo_held for an admin)."""
    from app.services import creator_push, nudity_check
    try:
        if not await creator_push.on(db, nudity_check.SWITCH):
            return "off"
        hold_on = await creator_push.on(db, nudity_check.HOLD_SWITCH)
        key = f"group-photo:{gid}:{url}"
        if not await nudity_check.claim(db, key):
            return "skipped"
        data = await nudity_check._fetch(url)
        found = await asyncio.to_thread(nudity_check._detect_many, [data]) if data else None
        if found is None:
            await nudity_check._finish(db, key, "failed")
            return "failed"
        v, shown = nudity_check.verdict(found)
        held = False
        if v == "strong" and hold_on:
            r = await db.groups.update_one({"_id": gid, "photo": url},
                                           {"$unset": {"photo": ""}, "$set": {"photo_held": url, "photo_held_at": _now()}})
            held = r.modified_count == 1
        await nudity_check._finish(db, key, "done", verdict=v, held=held, kind="group_photo", group_id=gid,
                                   found=shown[:12], url=url if v != "clean" else None)
        return v
    except Exception:
        logger.exception("groups: photo check failed for %s", gid)
        return "failed"


async def get(db, me_id: str, gid: str) -> dict:
    me = await _adult(db, me_id)
    g = await _group(db, gid)
    m = await _member(db, g, me["_id"])
    if m and m.get("state") == "banned":
        raise HTTPException(status_code=404, detail="This group isn't available")
    out = _group_out(g, m)
    if out["role"] in ("owner", "admin"):
        out["invite_link"] = _link(g)
    if m and m.get("state") == "member":   # 2.3.78 (238): "Say hi" only for someone who hasn't posted here
        out["posted"] = await db.group_messages.find_one({"group_id": g["_id"], "sender_id": me["_id"]}, {"_id": 1}) is not None
        out["here_now"] = await here_now(db, g)
    return out


HERE_MINUTES = 5


async def here_now(db, g) -> Optional[int]:
    """2.3.82 ("chat_look"): members who had this chat open in the last 5 minutes (opening it marks it read).
    Only a count, never who; None when the switch is off or nobody else is around, so the app shows nothing."""
    from app.services import creator_push
    if not await creator_push.on(db, "chat_look"):
        return None
    n = await db.group_members.count_documents({"group_id": g["_id"], "state": "member",
                                                "last_read": {"$gte": _now() - timedelta(minutes=HERE_MINUTES)}})
    return n if n >= 2 else None


async def join(db, me_id: str, *, gid: Optional[str] = None, code: Optional[str] = None) -> dict:
    from app.services import safe_mod
    await safe_mod.ensure_can(db, me_id, "join groups")
    me = await _adult(db, me_id)
    if code:
        g = await db.groups.find_one({"invite_code": code, "invite_on": True, "state": "active"})
        if not g:
            raise HTTPException(status_code=404, detail="This invite link has stopped working")
    else:
        g = await _group(db, gid)
    owner = await db.users.find_one({"_id": g["owner_id"]}, {"blocked_users": 1, "blocked_by": 1}) or {}
    if me["_id"] in _ids(owner.get("blocked_users")):
        raise HTTPException(status_code=404, detail="This group isn't available")
    m = await _member(db, g, me["_id"])
    if m and m.get("state") == "banned":
        raise HTTPException(status_code=404, detail="This group isn't available")
    if m and m.get("state") == "member":
        return _group_out(g, m)
    pending = g.get("join_mode") == "approve" and not (code and g.get("link_direct"))
    now = _now()
    if pending:
        await db.group_members.update_one({"_id": f"{g['_id']}:{me['_id']}"},
                                          {"$set": {"group_id": g["_id"], "user_id": me["_id"], "role": "member",
                                                    "state": "pending", "asked_at": now}}, upsert=True)
    else:
        if not await _add(db, g, me["_id"], now, await _notify0(db)):
            raise HTTPException(status_code=409, detail=f"This group is full ({MAX_MEMBERS} people)")
        from app.services import adoption
        await adoption.used(db, me["_id"], "groups")
    g = await _group(db, str(g["_id"]))
    return _group_out(g, await _member(db, g, me["_id"]))


async def _add(db, g: dict, uid: ObjectId, now: datetime, notify: str = "all") -> bool:
    """Take a seat atomically, then write the membership."""
    r = await db.groups.update_one({"_id": g["_id"], "members_count": {"$lt": MAX_MEMBERS}},
                                   {"$inc": {"members_count": 1}})
    if not r.modified_count:
        return False
    await db.group_members.update_one({"_id": f"{g['_id']}:{uid}"},
                                      {"$set": {"group_id": g["_id"], "user_id": uid, "role": "member",
                                                "state": "member", "joined_at": now, "notify": notify,
                                                "last_read": now}}, upsert=True)
    return True


async def _notify0(db) -> str:
    from app.services import groups_plus
    return await groups_plus.default_notify(db)


async def leave(db, me_id: str, gid: str) -> dict:
    me, g, m = await _need(db, gid, me_id)
    await db.group_members.delete_one({"_id": m["_id"]})
    await db.groups.update_one({"_id": g["_id"]}, {"$inc": {"members_count": -1}})
    if m["role"] == "owner":
        await _hand_over(db, g["_id"])
    return {"left": True}


async def _hand_over(db, gid: ObjectId) -> None:
    """The owner left: the longest-serving admin takes over, else the longest
    member; nobody left and the group closes."""
    nxt = await db.group_members.find({"group_id": gid, "state": "member"}) \
        .sort([("role", 1), ("joined_at", 1)]).limit(1).to_list(1)
    if nxt:
        await db.group_members.update_one({"_id": nxt[0]["_id"]}, {"$set": {"role": "owner"}})
        await db.groups.update_one({"_id": gid}, {"$set": {"owner_id": nxt[0]["user_id"]}})
    else:
        await db.groups.update_one({"_id": gid}, {"$set": {"state": "empty"}})


async def manage(db, me_id: str, gid: str, uid: str, action: str) -> dict:
    """approve | decline | remove | ban | admin | unadmin | mute | unmute"""
    me, g, m = await _need(db, gid, me_id, admin=True)
    target = await db.group_members.find_one({"_id": f"{g['_id']}:{_oid(uid)}"})
    if not target:
        raise HTTPException(status_code=404, detail="Not in this group")
    if target["role"] == "owner" or (target["role"] == "admin" and m["role"] != "owner" and action != "mute"):
        raise HTTPException(status_code=403, detail="Only the owner can change another admin")
    now = _now()
    if action == "approve":
        if target.get("state") != "pending":
            return {"ok": True}
        asked = target.get("asked_at")
        if isinstance(asked, datetime) and asked < now - timedelta(days=PENDING_DAYS):
            await db.group_members.delete_one({"_id": target["_id"], "state": "pending"})
            raise HTTPException(status_code=410, detail="This request expired. They can ask again.")
        if not await _add(db, g, target["user_id"], now, await _notify0(db)):
            raise HTTPException(status_code=409, detail="The group is full")
    elif action == "decline":
        await db.group_members.delete_one({"_id": target["_id"], "state": "pending"})
    elif action in ("remove", "ban"):
        was_member = target.get("state") == "member"
        if action == "ban":
            await db.group_members.update_one({"_id": target["_id"]}, {"$set": {"state": "banned", "role": "member"}})
        else:
            await db.group_members.delete_one({"_id": target["_id"]})
        if was_member:
            await db.groups.update_one({"_id": g["_id"]}, {"$inc": {"members_count": -1}})
    elif action in ("admin", "unadmin"):
        if m["role"] != "owner" or target.get("state") != "member":
            raise HTTPException(status_code=403, detail="Only the owner can make admins")
        await db.group_members.update_one({"_id": target["_id"]}, {"$set": {"role": "admin" if action == "admin" else "member"}})
    elif action == "mute":
        await db.group_members.update_one({"_id": target["_id"]}, {"$set": {"muted_until": now + timedelta(hours=MUTE_HOURS)}})
    elif action == "unmute":
        await db.group_members.update_one({"_id": target["_id"]}, {"$unset": {"muted_until": ""}})
    else:
        raise HTTPException(status_code=422, detail="Unknown action")
    return {"ok": True}


async def members(db, me_id: str, gid: str, state: str = "member") -> dict:
    me, g, m = await _need(db, gid, me_id, admin=state == "pending")
    q = {"group_id": g["_id"], "state": state}
    if state == "pending":
        q["asked_at"] = {"$gte": _now() - timedelta(days=PENDING_DAYS)}
    rows = await db.group_members.find(q).sort("joined_at" if state != "pending" else "asked_at", 1) \
        .limit(MAX_MEMBERS).to_list(MAX_MEMBERS)
    people = {u["_id"]: u async for u in db.users.find({"_id": {"$in": [r["user_id"] for r in rows]}},
                                                       {"username": 1, "display_name": 1, "profile_picture": 1,
                                                        "created_at": 1, "videos_count": 1})}

    def one(r):
        p = people[r["user_id"]]
        out = {"id": str(r["user_id"]), "role": r.get("role"), "username": p.get("username"),
               "display_name": p.get("display_name"), "profile_picture": p.get("profile_picture")}
        if state == "pending":  # what an admin needs to decide: how long on Wano, how many posts
            made = p.get("created_at")
            out["on_wano_since"] = made.isoformat() if isinstance(made, datetime) else None
            out["posts"] = int(p.get("videos_count") or 0)
            out["asked_at"] = r["asked_at"].isoformat() if isinstance(r.get("asked_at"), datetime) else None
        return out
    return {"members": [one(r) for r in rows if r["user_id"] in people]}


async def add_settings(db, me_id: str, who: Optional[str] = None) -> dict:
    """Who may add me to a group directly: people I follow (default), anyone, nobody."""
    uid = _oid(me_id)
    if who is not None:
        if who not in ADD_WHO:
            raise HTTPException(status_code=422, detail="following, anyone or nobody")
        await db.users.update_one({"_id": uid}, {"$set": {"groups_add": who}})
    u = await db.users.find_one({"_id": uid}, {"groups_add": 1}) or {}
    return {"who_can_add": u.get("groups_add") if u.get("groups_add") in ADD_WHO else "following"}


async def add_member(db, me_id: str, gid: str, uid: str) -> dict:
    """A group admin adds someone directly, if that person allows it."""
    me, g, m = await _need(db, gid, me_id, admin=True)
    target = await db.users.find_one({"_id": _oid(uid)})
    from app.services import show_me
    if not target or target["_id"] == me["_id"] or not show_me.adult(target) or show_me._blocked(me, target):
        raise HTTPException(status_code=404, detail="You can't add this person")
    who = target.get("groups_add") if target.get("groups_add") in ADD_WHO else "following"
    if who == "nobody" or (who == "following" and me["_id"] not in _ids(target.get("following"))):
        raise HTTPException(status_code=403, detail="They only let people they follow add them. Send them the invite link instead.")
    tm = await _member(db, g, target["_id"])
    if tm and tm.get("state") == "banned":
        raise HTTPException(status_code=404, detail="You can't add this person")
    if tm and tm.get("state") == "member":
        return {"ok": True, "already": True}
    if not await _take(db, f"add:{me['_id']}", ADDS_PER_DAY, 86400):
        raise HTTPException(status_code=429, detail=f"You can add {ADDS_PER_DAY} people a day")
    if not await _add(db, g, target["_id"], _now(), await _notify0(db)):
        raise HTTPException(status_code=409, detail=f"This group is full ({MAX_MEMBERS} people)")
    await db.group_members.update_one({"_id": f"{g['_id']}:{target['_id']}"}, {"$set": {"added_by": me["_id"]}})
    return {"ok": True}


async def mine(db, me_id: str) -> dict:
    me = await _adult(db, me_id)
    rows = await db.group_members.find({"user_id": me["_id"], "state": "member"}).to_list(200)
    gs = {g["_id"]: g async for g in db.groups.find({"_id": {"$in": [r["group_id"] for r in rows]}, "state": "active"})}
    out = []
    for r in rows:
        g = gs.get(r["group_id"])
        if not g:
            continue
        unread = await db.group_messages.count_documents({"group_id": g["_id"], "created_at": {"$gt": r.get("last_read") or r["joined_at"]},
                                                          "sender_id": {"$ne": me["_id"]}, "deleted": {"$ne": True}})
        last = await db.group_messages.find({"group_id": g["_id"], "deleted": {"$ne": True}}).sort("created_at", -1).limit(1).to_list(1)
        out.append({**_group_out(g, r), "unread": min(unread, 99),
                    "last": (_snip(last[0]) if last else None), "last_at": last[0]["created_at"].isoformat() + "Z" if last else None})
    out.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return {"groups": out}


def _snip(msg: dict) -> str:
    if msg.get("kind") == "voice":
        return "\U0001F3A4 Voice note"
    if msg.get("kind") == "post":
        return "Shared a Wano post"
    if msg.get("kind") == "poll":
        return "\U0001F4CA " + ((msg.get("poll") or {}).get("question") or "Poll")[:70]
    if msg.get("kind") == "photo":
        n = len(msg.get("media") or [])
        return "\U0001F4F7 " + (msg.get("text") or ("Photo" if n == 1 else f"{n} photos"))[:70]
    if msg.get("kind") == "clip":
        return "\U0001F3AC " + (msg.get("text") or "Video")[:70]
    if msg.get("kind") == "event":
        return "\U0001F4C5 " + ((msg.get("event") or {}).get("title") or "Event")[:70]
    return (msg.get("text") or "")[:80]


# ------------------------------------------------------------------ directory
async def directory(db, me_id: str, q: str = "", place_id: Optional[str] = None, topic: Optional[str] = None) -> dict:
    await _adult(db, me_id)
    query = {"state": "active", "listed": {"$ne": False}}
    if q:
        query["name_lower"] = {"$regex": re.escape(q.lower().strip()[:40])}
    if place_id:
        query["place_id"] = place_id
    if topic in TOPICS:
        query["topic"] = topic
    rows = await db.groups.find(query).sort([("verified", -1), ("members_count", -1)]).limit(30).to_list(30)
    day = _now() - timedelta(days=1)
    out = []
    for g in rows:
        today = await db.group_messages.count_documents({"group_id": g["_id"], "kind": "post", "created_at": {"$gte": day},
                                                         "deleted": {"$ne": True}})
        cover = await _cover(db, g["_id"])
        out.append({**_group_out(g), "posts_today": today, "cover": cover})
    return {"groups": out}


# ------------------------------------------------------------------ near you (2.3.76, "groups_v2" in the app)
# The starter group for each country, and the ones for everyone.
STARTER_BY_COUNTRY = {"UG": "Uganda on Wano", "NG": "Naija on Wano", "KE": "Kenya on Wano", "GH": "Ghana on Wano",
                      "GB": "Africans in the UK", "US": "Africans in the USA", "CA": "Africans in Canada",
                      **{c: "Africans in the Gulf" for c in ("AE", "SA", "QA", "KW", "OM", "BH")}}
STARTERS_FOR_EVERYONE = ("AFCON 2027 fans", "Afrobeats & Amapiano", "Wano TV film club", "Food from home")
NEAR_KM = 50
NEAR_MAX = 20
VIDEO_GROUP_DAYS = 30


async def _alive(db, g: dict) -> dict:
    """What makes a group look lived-in: posts today, when someone last posted,
    and up to 3 recent public videos (thumbnails only)."""
    day = _now() - timedelta(days=1)
    today = await db.group_messages.count_documents({"group_id": g["_id"], "kind": "post", "created_at": {"$gte": day},
                                                     "deleted": {"$ne": True}})
    last = await db.group_messages.find({"group_id": g["_id"], "deleted": {"$ne": True}}, {"created_at": 1}) \
        .sort("created_at", -1).limit(1).to_list(1)
    clips = []
    async for m in db.group_messages.find({"group_id": g["_id"], "kind": "post", "deleted": {"$ne": True}},
                                          {"post_id": 1}).sort("created_at", -1).limit(8):
        v = await _public_post(db, m.get("post_id"))
        if v and str(v["_id"]) not in {c["video_id"] for c in clips}:
            clips.append({"video_id": str(v["_id"]), "thumbnail": (v.get("urls") or {}).get("thumbnail"),
                          "title": (v.get("title") or "")[:60]})
        if len(clips) >= 3:
            break
    return {"posts_today": today, "last_post_at": last[0]["created_at"].isoformat() + "Z" if last else None,
            "clips": clips, "cover": ({"video_id": clips[0]["video_id"], "thumbnail": clips[0]["thumbnail"]} if clips else None)}


async def _with_me(db, rows: List[dict], me_id: ObjectId) -> List[dict]:
    ms = {m["group_id"]: m async for m in db.group_members.find(
        {"_id": {"$in": [f"{g['_id']}:{me_id}" for g in rows]}})}
    return [{**_group_out(g, ms.get(g["_id"])), **(await _alive(db, g))} for g in rows]


async def near(db, me_id: str) -> dict:
    """Groups for the viewer's area (within NEAR_KM of the place they picked),
    then Wano's starter group for their country, then the starters for
    everyone. Listed, active groups only; nothing about who's in them."""
    from app.services import places
    me = await _adult(db, me_id)
    pid = places.area_of(me)
    center = await places.get(db, pid) if pid else None
    rows: List[dict] = []
    seen = set()
    if center:
        ids = places.within(center, NEAR_KM)
        async for g in db.groups.find({"state": "active", "listed": {"$ne": False}, "place_id": {"$in": ids}}) \
                .sort([("verified", -1), ("members_count", -1)]).limit(NEAR_MAX):
            rows.append(g)
            seen.add(g["_id"])
    country = str(((me.get("localization") or {}).get("country") or (center or {}).get("country") or "")).upper()
    from app.services import groups_plus
    mine_ = (await groups_plus.serving(db)).get(country)  # Admin > Countries decides; built-in names before that
    if mine_ and mine_.get("listed", True) is not False and mine_["_id"] not in seen:
        rows.append(mine_)
        seen.add(mine_["_id"])
    names = [n for n in STARTERS_FOR_EVERYONE if n]
    starters = {g["name_lower"]: g async for g in db.groups.find(
        {"state": "active", "starter": True, "listed": {"$ne": False}, "name_lower": {"$in": [n.lower() for n in names]}})}
    for n in names:
        g = starters.get(n.lower())
        if g and g["_id"] not in seen:
            rows.append(g)
            seen.add(g["_id"])
    rows = rows[:NEAR_MAX]
    return {"place": places.out(center) if center else None, "groups": await _with_me(db, rows, me["_id"])}


async def for_video(db, me_id: str, vid: str) -> dict:
    """The group a video's creator shared it in (listed, active, last 30 days),
    for "Shared in a group · Ask to join" under the video. How many of its
    members the viewer follows is a number only, never who."""
    me = await _adult(db, me_id)
    v = await _public_post(db, _oid(vid))
    if not v:
        return {"group": None}
    since = _now() - timedelta(days=VIDEO_GROUP_DAYS)
    async for m in db.group_messages.find({"post_id": v["_id"], "kind": "post", "sender_id": v.get("creator_id"),
                                           "deleted": {"$ne": True}, "created_at": {"$gte": since}},
                                          {"group_id": 1}).sort("created_at", -1).limit(5):
        g = await db.groups.find_one({"_id": m["group_id"], "state": "active", "listed": {"$ne": False}})
        if not g:
            continue
        following = [f for f in (me.get("following") or []) if isinstance(f, ObjectId)][:2000]
        known = await db.group_members.count_documents({"group_id": g["_id"], "state": "member",
                                                        "user_id": {"$in": following}}) if following else 0
        out = (await _with_me(db, [g], me["_id"]))[0]
        return {"group": {**out, "people_you_follow": known}}
    return {"group": None}


async def _cover(db, gid: ObjectId) -> Optional[dict]:
    last = await db.group_messages.find({"group_id": gid, "kind": "post", "deleted": {"$ne": True}}) \
        .sort("created_at", -1).limit(5).to_list(5)
    for m in last:
        v = await _public_post(db, m.get("post_id"))
        if v:
            return {"video_id": str(v["_id"]), "thumbnail": (v.get("urls") or {}).get("thumbnail")}
    return None


async def _public_post(db, pid) -> Optional[dict]:
    from app.services import guest_safe
    from app.services.creators import _showable
    if not isinstance(pid, ObjectId):
        return None
    v = await db.videos.find_one({"_id": pid, **_showable(), "moderation.state": {"$nin": ["held", "removed"]}})
    if not v:
        return None
    c = await db.users.find_one({"_id": v.get("creator_id")})
    return v if guest_safe.public_ok(c) else None


# ------------------------------------------------------------------ messages
def _shown_text(m: dict) -> str:
    """Older apps only show text: a poll, photo, video or event gets words they can show."""
    k = m.get("kind")
    if k == "poll":
        return _snip(m) + " (update Wano to vote)"
    if k in ("photo", "clip"):
        from app.services import chat_media as cm
        cap = m.get("text") or ""
        return f"{cm.old_app_text(m.get('media'))}{(': ' + cap) if cap else ''}"
    if k == "event":
        return _snip(m) + " (update Wano to see the event)"
    return m.get("text")


def _msg_out(m: dict, me: ObjectId, people: dict, posts: dict, replies: Optional[dict] = None) -> dict:
    from app.services import groups_plus as gp
    u = people.get(m["sender_id"], {})
    hidden = m.get("deleted") or m.get("hidden")
    extra = {}
    if not hidden:  # 2.3.77 ("groups_live"): reactions, replies, polls
        if m.get("reactions"):
            extra["reactions"] = gp.reactions_out(m["reactions"], me)
        if m.get("kind") == "poll":
            extra["poll"] = gp.poll_out(m.get("poll"), me)
        if isinstance(m.get("reply_to"), ObjectId):
            extra["reply"] = (replies or {}).get(m["reply_to"]) or {"id": str(m["reply_to"]), "text": None,
                                                                     "deleted": True}
    if not hidden:  # 2.3.78 ("chat_media", "groups_more")
        from app.services import chat_media as cm
        if m.get("media"):
            extra["media"] = cm.out(m["media"])
            extra["caption"] = m.get("text") or None
        if m.get("kind") == "event":
            extra["event"] = gp.event_out(m.get("event"), me)
        if m.get("edited_at"):
            extra["edited"] = True
        if m.get("forwarded"):
            extra["forwarded"] = True
            extra["forwarded_many"] = int(m.get("forward_chain") or 0) >= gp.FORWARD_MANY
        if m.get("not_confirmed"):
            extra["not_confirmed"] = True
    return {**extra, "id": str(m["_id"]), "kind": m.get("kind", "text"), "mine": m["sender_id"] == me,
            "sender": {"id": str(m["sender_id"]), "username": u.get("username"), "display_name": u.get("display_name"),
                       "role": m.get("role")},
            # a poll reads as text on apps before 2.3.77
            "text": None if hidden else _shown_text(m),
            "deleted": bool(hidden),
            "voice": None if hidden else m.get("voice"),
            "post": None if hidden else posts.get(m.get("post_id")),
            "scam": None if hidden or m["sender_id"] == me else m.get("scam"),
            "at": m["created_at"].isoformat() + "Z"}


async def _post_extra(db, v: dict) -> dict:
    """2.3.78 ("groups_polish"): who made a shared post and how long it is, for the
    bigger card in the chat. Older apps ignore these."""
    c = await db.users.find_one({"_id": v.get("creator_id")}, {"username": 1, "display_name": 1, "profile_picture": 1})
    try:
        secs = float(v.get("end") or 0) - float(v.get("start") or 0)
    except (TypeError, ValueError):
        secs = 0
    return {"creator": {"username": (c or {}).get("username"), "display_name": (c or {}).get("display_name"),
                        "profile_picture": (c or {}).get("profile_picture")} if c else None,
            "seconds": int(round(secs)) if 0 < secs < 24 * 3600 else None,
            "caption": " ".join(str(v.get("description") or "").split())[:140] or None}


async def _posts_for(db, ids) -> dict:
    out = {}
    for pid in {i for i in ids if isinstance(i, ObjectId)}:
        v = await _public_post(db, pid)
        if v:
            out[pid] = {"id": str(v["_id"]), "thumbnail": (v.get("urls") or {}).get("thumbnail"),
                        "title": v.get("title") or v.get("description") or "", **await _post_extra(db, v)}
    return out


async def send(db, me_id: str, gid: str, *, text=None, post_id=None, client_id=None, voice=None,
               reply_to=None, poll=None, media=None, media_scam=None, event=None) -> dict:
    from app.services import comment_guard, nudity_check, safe_mod
    await safe_mod.ensure_can(db, me_id, "send messages")
    me, g, m = await _need(db, gid, me_id)
    now = _now()
    mu = m.get("muted_until")
    if isinstance(mu, datetime) and mu > now:
        raise HTTPException(status_code=403, detail="You're muted in this group for now")
    if g.get("admins_only_post") and m["role"] not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only admins can post in this group")
    if isinstance(client_id, str):
        prev = await db.group_messages.find_one({"group_id": g["_id"], "sender_id": me["_id"], "client_id": client_id})
        if prev:
            return await _one(db, prev, me["_id"])
    from app.services import groups_plus as gp
    await gp.before_send(db, g, me, m, now)
    if (reply_to or poll) and not await gp.on(db, gp.LIVE):
        raise HTTPException(status_code=404, detail="Not found")
    if event is not None and not await gp.on(db, gp.MORE):
        raise HTTPException(status_code=404, detail="Not found")
    await gp.check_mentions(db, text, m)
    if not await _take(db, f"send:{me['_id']}", SEND_PER_MINUTE, 60):
        raise HTTPException(status_code=429, detail="Slow down a little")
    doc = {"group_id": g["_id"], "sender_id": me["_id"], "created_at": now, "role": m["role"],
           "client_id": client_id if isinstance(client_id, str) else None, "reports": []}
    if reply_to:
        orig = await db.group_messages.find_one({"_id": _oid(reply_to, "Message not found"), "group_id": g["_id"],
                                                 "deleted": {"$ne": True}}, {"sender_id": 1})
        if not orig:
            raise HTTPException(status_code=404, detail="Message not found")
        doc.update({"reply_to": orig["_id"], "reply_to_sender": orig["sender_id"]})
    if media is not None:
        doc.update({"kind": "clip" if any(i.get("type") == "clip" for i in media) else "photo", "media": media})
        if text:
            doc["text"] = _clean(text, TEXT_MAX, "message")
    elif event is not None:
        doc.update({"kind": "event", "event": gp.clean_event(event, admin=m["role"] in ("owner", "admin"))})
    elif poll is not None:
        if voice is not None or post_id:
            raise HTTPException(status_code=422, detail="A poll is its own message")
        doc.update({"kind": "poll", "poll": gp.clean_poll(poll)})
    elif voice is not None:
        doc.update({"kind": "voice", "voice": voice})
    elif post_id:
        v = await _public_post(db, _oid(post_id, "Post not found"))
        if not v:
            raise HTTPException(status_code=404, detail="Post not found")
        doc.update({"kind": "post", "post_id": v["_id"]})
        if text:
            doc["text"] = _clean(text, TEXT_MAX, "message")
    else:
        doc.update({"kind": "text", "text": _clean(text, TEXT_MAX, "message")})
    t = doc.get("text") or ""
    if t:
        new = (now - (m.get("joined_at") or now)) < timedelta(hours=NEW_MEMBER_HOURS) and m["role"] == "member"
        link = comment_guard.has_link(t)
        if link and (g.get("links_off") and m["role"] == "member"):
            raise HTTPException(status_code=403, detail="Links are off in this group")
        if new and (link or _PHONE.search(t)):
            raise HTTPException(status_code=403, detail=f"New members can share links and numbers after {NEW_MEMBER_HOURS} hours")
        if nudity_check.text_verdict([t])[0] == "strong" or comment_guard.has_blocked_word(t, ["kill yourself", "kys"]):
            raise HTTPException(status_code=422, detail="That message breaks Wano's rules")
        why = scam_reason(t)
        if why:
            doc["scam"] = {"reason": why, "label": "Be careful: this message asks for money or personal contact. "
                                                   "Wano never asks for money in groups."}
    if media_scam and not doc.get("scam"):
        from app.services import chat_media as cm
        doc["scam"] = {"reason": media_scam, "label": cm.SCAM_LABEL}
    res = await db.group_messages.insert_one(doc)
    doc["_id"] = res.inserted_id
    if doc.get("scam"):
        if not await gp.strike_everywhere(db, g, me, now):
            await _strike(db, g, me, m, now)
    await db.group_members.update_one({"_id": m["_id"]}, {"$set": {"last_read": now, "last_sent": now}})
    _push_later(db, g, me, doc)
    return await _one(db, doc, me["_id"])


async def send_media(db, me_id: str, gid: str, files, caption=None, client_id=None, reply_to=None) -> dict:
    """2.3.78 ("chat_media"): photos or one clip, checked and cleaned by chat_media."""
    from app.services import chat_media as cm, safe_mod
    await safe_mod.ensure_can(db, me_id, "send messages")
    me, g, m = await _need(db, gid, me_id)
    await cm.require(db, me)
    if isinstance(client_id, str):
        prev = await db.group_messages.find_one({"group_id": g["_id"], "sender_id": me["_id"], "client_id": client_id})
        if prev:
            return await _one(db, prev, me["_id"])
    now = _now()
    if m["role"] == "member" and (now - (m.get("joined_at") or now)) < timedelta(hours=NEW_MEMBER_HOURS):
        raise HTTPException(status_code=403, detail=f"New members can share photos and videos after {NEW_MEMBER_HOURS} hours")
    mu = m.get("muted_until")
    if isinstance(mu, datetime) and mu > now:
        raise HTTPException(status_code=403, detail="You're muted in this group for now")
    if g.get("admins_only_post") and m["role"] not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only admins can post in this group")
    items, why = await cm.prepare(db, me, files)
    try:
        return await send(db, me_id, gid, text=caption or None, client_id=client_id, reply_to=reply_to,
                          media=items, media_scam=why)
    except BaseException:
        await cm.drop(items)
        raise


async def _strike(db, g: dict, me: dict, m: dict, now: datetime):
    n = await db.group_messages.count_documents({"group_id": g["_id"], "sender_id": me["_id"], "scam": {"$exists": True},
                                                 "created_at": {"$gte": now - timedelta(days=1)}})
    if n >= SCAM_STRIKES:
        await db.group_members.update_one({"_id": m["_id"]}, {"$set": {"muted_until": now + timedelta(hours=MUTE_HOURS)}})
        await db.group_reports.insert_one({"group_id": g["_id"], "user_id": me["_id"], "reason": "scam_shield",
                                           "at": now, "auto": True, "open": True})


async def _one(db, m: dict, me: ObjectId) -> dict:
    people = {u["_id"]: u async for u in db.users.find({"_id": m["sender_id"]}, {"username": 1, "display_name": 1})}
    return _msg_out(m, me, people, await _posts_for(db, [m.get("post_id")]), await _replies_for(db, [m]))


async def _replies_for(db, rows: List[dict]) -> dict:
    """The message each reply answers: who and a short snippet (never a hidden one's words)."""
    ids = list({r["reply_to"] for r in rows if isinstance(r.get("reply_to"), ObjectId)})
    if not ids:
        return {}
    orig = await db.group_messages.find({"_id": {"$in": ids}}).to_list(len(ids))
    people = {u["_id"]: u async for u in db.users.find({"_id": {"$in": [o["sender_id"] for o in orig]}},
                                                       {"username": 1, "display_name": 1})}
    out = {}
    for o in orig:
        gone = bool(o.get("deleted") or o.get("hidden"))
        p = people.get(o["sender_id"], {})
        out[o["_id"]] = {"id": str(o["_id"]), "deleted": gone, "text": None if gone else _snip(o),
                         "sender": {"id": str(o["sender_id"]), "username": p.get("username"),
                                    "display_name": p.get("display_name")}}
    return out


async def page(db, me_id: str, gid: str, before: Optional[str] = None, limit: int = 40) -> dict:
    me, g, m = await _need(db, gid, me_id)
    q = {"group_id": g["_id"]}
    if before:
        q["_id"] = {"$lt": _oid(before)}
    blocked = _ids(me.get("blocked_users"))
    rows = await db.group_messages.find(q).sort("_id", -1).limit(limit).to_list(limit)
    rows = [r for r in rows if r["sender_id"] not in blocked]
    people = {u["_id"]: u async for u in db.users.find({"_id": {"$in": list({r["sender_id"] for r in rows})}},
                                                       {"username": 1, "display_name": 1})}
    posts = await _posts_for(db, [r.get("post_id") for r in rows])
    replies = await _replies_for(db, rows)
    await db.group_members.update_one({"_id": m["_id"]}, {"$set": {"last_read": _now()}})
    out = {"messages": [_msg_out(r, me["_id"], people, posts, replies) for r in reversed(rows)], "more": len(rows) == limit}
    if not before:
        from app.services import groups_plus
        out["pinned"] = await groups_plus.pinned(db, g, me["_id"])
    return out


async def delete_message(db, me_id: str, gid: str, mid: str) -> dict:
    me, g, m = await _need(db, gid, me_id)
    msg = await db.group_messages.find_one({"_id": _oid(mid), "group_id": g["_id"]})
    if not msg:
        raise HTTPException(status_code=404, detail="Not found")
    if msg["sender_id"] != me["_id"] and m["role"] not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only admins can delete other people's messages")
    await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {"deleted": True, "deleted_by": me["_id"]},
                                                             "$unset": {"text": "", "voice": "", "media": "", "event": ""}})
    if msg.get("media"):
        from app.services import chat_media as cm
        await cm.drop(msg["media"])
    if msg.get("voice", {}).get("audio_key"):
        from app.services import messages as dm
        await dm._drop_audio(msg["voice"]["audio_key"])
    return {"deleted": True}


async def report(db, me_id: str, gid: str, mid: Optional[str], reason: str, uid: Optional[str] = None) -> dict:
    me = await _adult(db, me_id)
    g = await _group(db, gid)
    if reason == "under_18":
        from app.services import groups_plus
        mm = await _member(db, g, me["_id"])
        if not mm or mm.get("state") != "member":
            raise HTTPException(status_code=403, detail="Join the group first")
        if not uid:
            raise HTTPException(status_code=422, detail="Who may be under 18?")
        await groups_plus.report_person(db, me, g, uid, mm.get("role"))
        return {"reported": True}
    doc = {"group_id": g["_id"], "user_id": me["_id"], "reason": reason, "at": _now(), "open": True}
    if mid:
        msg = await db.group_messages.find_one({"_id": _oid(mid), "group_id": g["_id"]})
        if not msg:
            raise HTTPException(status_code=404, detail="Not found")
        doc["message_id"] = msg["_id"]
        doc["sender_id"] = msg["sender_id"]
        r = await db.group_messages.update_one({"_id": msg["_id"], "reports": {"$ne": me["_id"]}},
                                               {"$push": {"reports": me["_id"]}})
        if reason == "private_photo" and msg.get("media"):   # "This is me / private photo": hidden at once
            await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {"hidden": True}})
        elif r.modified_count and len(msg.get("reports") or []) + 1 >= REPORTS_TO_HIDE:
            await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {"hidden": True}})
    await db.group_reports.update_one({"group_id": g["_id"], "user_id": me["_id"], "message_id": doc.get("message_id")},
                                      {"$setOnInsert": doc}, upsert=True)
    return {"reported": True}


async def notify(db, me_id: str, gid: str, level: str) -> dict:
    if level not in ("all", "mentions", "none"):
        raise HTTPException(status_code=422, detail="all, mentions or none")
    me, g, m = await _need(db, gid, me_id)
    await db.group_members.update_one({"_id": m["_id"]}, {"$set": {"notify": level}})
    return {"notify": level}


# ------------------------------------------------------------------ push
_tasks: set = set()


def _push_later(db, g, sender, msg):
    try:
        t = asyncio.get_running_loop().create_task(_push(db, g, sender, msg))
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
    except RuntimeError:
        pass


async def _push(db, g: dict, sender: dict, msg: dict):
    from app.services import growth_notifications as gn
    try:
        name = "@" + (sender.get("username") or "someone")
        text = msg.get("text") or ""
        mentioned = set(re.findall(r"@([A-Za-z0-9_.]{2,30})", text))
        everyone = msg.get("role") in ("owner", "admin") and bool(re.search(r"@(everyone|all)\b", text, re.I))
        now = _now()
        async for r in db.group_members.find({"group_id": g["_id"], "state": "member", "user_id": {"$ne": sender["_id"]},
                                              "notify": {"$ne": "none"}}):
            u = await db.users.find_one({"_id": r["user_id"]}, {"username": 1, "expo_push_tokens": 1, "blocked_users": 1})
            if not u or sender["_id"] in _ids(u.get("blocked_users")):
                continue
            if r.get("notify") == "mentions" and u.get("username") not in mentioned and not everyone \
                    and msg.get("reply_to_sender") != r["user_id"]:  # "Mentions and replies"
                continue
            ok = await db.group_members.update_one(
                {"_id": r["_id"], "$or": [{"last_push": {"$exists": False}},
                                          {"last_push": {"$lte": now - timedelta(seconds=PUSH_GAP_SECONDS)}}]},
                {"$set": {"last_push": now}})
            if not ok.modified_count:
                continue
            body = f"{name}: " + (_snip(msg) if not msg.get("scam") else "New message")
            for t in gn._tokens(u):
                await gn._send_one(t, body[:140], {"type": "group_message", "group_id": str(g["_id"])}, g["name"])
    except Exception:
        logger.exception("group push failed")


# ------------------------------------------------------------------ public page
async def public(db, code: str) -> Optional[dict]:
    """The WhatsApp page: name, size, the owner's welcome, this week's shared
    Wano posts. Never messages or a member list."""
    from app.services import guest_safe
    g = await db.groups.find_one({"invite_code": code, "invite_on": True, "state": "active"})
    if not g:
        return None
    owner = await db.users.find_one({"_id": g["owner_id"]})
    week = _now() - timedelta(days=7)
    rows = await db.group_messages.find({"group_id": g["_id"], "kind": "post", "created_at": {"$gte": week},
                                         "deleted": {"$ne": True}, "hidden": {"$ne": True}}).sort("created_at", -1) \
        .limit(12).to_list(12)
    reel = []
    for r in rows:
        v = await _public_post(db, r.get("post_id"))
        if v and str(v["_id"]) not in [x["id"] for x in reel]:
            reel.append({"id": str(v["_id"]), "thumbnail": (v.get("urls") or {}).get("thumbnail"),
                         "title": (v.get("title") or v.get("description") or "")[:60]})
        if len(reel) >= 3:
            break
    return {**_group_out(g), "admin": (owner.get("display_name") or owner.get("username")) if guest_safe.public_ok(owner) else None,
            "reel": reel}


# ------------------------------------------------------------------ admin
def _admin_media(items):
    from app.services import chat_media as cm
    return cm.out(items)


async def admin_view(db) -> dict:
    reports = await db.group_reports.find({"open": True}).sort("at", -1).limit(100).to_list(100)
    # photo reports first: a private or abusive picture is the most urgent thing on the list
    media_ids = {m["_id"] async for m in db.group_messages.find(
        {"_id": {"$in": [r["message_id"] for r in reports if r.get("message_id")]}, "media": {"$exists": True}}, {"_id": 1})}
    reports.sort(key=lambda r: (r.get("message_id") not in media_ids, r.get("reason") != "private_photo"))
    gs = {g["_id"]: g async for g in db.groups.find({"_id": {"$in": [r["group_id"] for r in reports]}})}
    msgs = {m["_id"]: m async for m in db.group_messages.find({"_id": {"$in": [r["message_id"] for r in reports if r.get("message_id")]}})}
    return {"groups": await db.groups.count_documents({"state": "active"}),
            "reports": [{"id": str(r["_id"]), "group": gs.get(r["group_id"], {}).get("name"), "group_id": str(r["group_id"]),
                         "reason": r.get("reason"), "auto": bool(r.get("auto")),
                         "text": (msgs.get(r.get("message_id")) or {}).get("text"),
                         # 2.3.78: the pictures, so staff can judge (Admin shows them blurred until clicked)
                         "media": _admin_media((msgs.get(r.get("message_id")) or {}).get("media")),
                         "about_user": str(r.get("target_id") or r.get("sender_id") or "") or None,
                         "at": r["at"].isoformat() + "Z"} for r in reports],
            "oldest_open_hours": round((_now() - reports[-1]["at"]).total_seconds() / 3600, 1) if reports else 0}


async def admin_action(db, gid: str, action: str) -> dict:
    s = {"verify": {"verified": True}, "unverify": {"verified": False}, "hide": {"state": "hidden"},
         "restore": {"state": "active"}}.get(action)
    if not s:
        raise HTTPException(status_code=422, detail="verify, unverify, hide or restore")
    r = await db.groups.update_one({"_id": _oid(gid)}, {"$set": s})
    if not r.matched_count:
        raise HTTPException(status_code=404, detail="Not found")
    if action in ("hide", "restore"):
        await db.group_reports.update_many({"group_id": _oid(gid)}, {"$set": {"open": False}})
    return {"ok": True}


# ------------------------------------------------------------------ starter groups
# Wano's own groups, so the first group anyone opens already has people and
# videos in it (Dec 2026). Run by the official account (users.official, the
# @WanoTeam badge), verified, listed, open to any adult (the scam shield and the
# new-member rules still apply). Can be made while the groups switch is off.
STARTERS = [
    ("Uganda on Wano", "Ugandans at home and everywhere: share what's happening, from Kampala to Kumi.", "other"),
    ("Naija on Wano", "Nigerians at home and abroad: the gist, the music, the food, the vibes.", "other"),
    ("Kenya on Wano", "Kenyans everywhere: share your town, your music and your moments.", "other"),
    ("Ghana on Wano", "Ghanaians at home and abroad: share home with each other.", "other"),
    ("Africans in the UK", "Home people in the UK: meet up, share home, help each other settle.", "home_abroad"),
    ("Africans in the USA", "Home people in the USA: share home, find your people near you.", "home_abroad"),
    ("Africans in Canada", "Home people in Canada: share home and find your people.", "home_abroad"),
    ("Africans in the Gulf", "Home people in the Gulf: share home and look out for each other.", "home_abroad"),
    ("AFCON 2027 fans", "Uganda, Kenya and Tanzania host AFCON 2027. Share the build-up, the matches and the celebrations.", "football"),
    ("Afrobeats & Amapiano", "New songs, dances and the sounds shaping African music.", "music"),
    ("Wano TV film club", "Talk about African films and series on Wano TV, and what to watch next.", "other"),
    ("Food from home", "The dishes you grew up on: cook them, film them, find them abroad.", "other"),
]


async def starters(db, admin_id: str) -> dict:
    """Make any starter group that doesn't exist yet (by name). Safe to run again."""
    owner = await db.users.find_one({"official": True, "is_active": True}, {"_id": 1}, sort=[("_id", 1)])
    if not owner:
        raise HTTPException(status_code=409, detail="No official Wano Team account is set")
    now = _now()
    made, kept = [], []
    for name, about, topic in STARTERS:
        if await db.groups.find_one({"name_lower": name.lower(), "state": "active", "starter": True}, {"_id": 1}):
            kept.append(name)
            continue
        g = {"name": name, "about": about, "topic": topic, "place_id": None, "join_mode": "open", "listed": True,
             "owner_id": owner["_id"], "members_count": 1, "created_at": now, "state": "active", "verified": True,
             "invite_code": _code(), "invite_on": True, "admins_only_post": False, "links_off": False,
             "name_lower": name.lower(), "starter": True, "made_by": _oid(admin_id),
             "countries": [c for c, n in STARTER_BY_COUNTRY.items() if n == name]}
        g["_id"] = (await db.groups.insert_one(g)).inserted_id
        await db.group_members.insert_one({"_id": f"{g['_id']}:{owner['_id']}", "group_id": g["_id"],
                                           "user_id": owner["_id"], "role": "owner", "state": "member",
                                           "joined_at": now, "notify": "all", "last_read": now})
        made.append(name)
    return {"made": made, "already": kept}


async def admin_list(db) -> List[dict]:
    rows = await db.groups.find({"state": {"$in": ["active", "hidden"]}}).sort([("starter", -1), ("members_count", -1)]) \
        .limit(200).to_list(200)
    return [{"id": str(g["_id"]), "name": g["name"], "members": int(g.get("members_count") or 0),
             "verified": bool(g.get("verified")), "starter": bool(g.get("starter")), "state": g.get("state"),
             "join_mode": g.get("join_mode", "open"), "listed": bool(g.get("listed", True)),
             "link": _link(g)} for g in rows]


async def ensure_indexes(db):
    try:
        await db.groups.create_index("invite_code")
        await db.groups.create_index([("state", 1), ("listed", 1), ("members_count", -1)])
        await db.group_members.create_index([("user_id", 1), ("state", 1)])
        await db.group_members.create_index([("group_id", 1), ("state", 1), ("joined_at", 1)])
        await db.group_messages.create_index([("group_id", 1), ("_id", -1)])
        await db.group_messages.create_index([("group_id", 1), ("sender_id", 1)])
        await db.group_messages.create_index([("group_id", 1), ("kind", 1), ("created_at", -1)])
        await db.group_messages.create_index([("post_id", 1), ("kind", 1), ("created_at", -1)])
        await db.group_reports.create_index([("open", 1), ("at", -1)])
    except Exception:
        logger.warning("groups indexes not made")


async def send_voice(db, me_id: str, gid: str, data: bytes, duration_ms: int, client_id=None) -> dict:
    """A voice note (1 s to 2 min, m4a), stored like chat voice messages."""
    import uuid
    from app.core.config import settings
    from app.services import messages as dm, quick_posts as qp
    await _need(db, gid, me_id)
    if len(data) > dm.VOICE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="That voice note is too long")
    if not qp.is_m4a(data):
        raise HTTPException(status_code=400, detail="That isn't a voice note")
    real = qp.m4a_duration_ms(data)
    if real is None or not (dm.VOICE_MIN_MS <= real <= dm.VOICE_MAX_MS):
        raise HTTPException(status_code=400, detail="Voice notes are 1 second to 2 minutes")
    key = f"group-voice/{gid}/{uuid.uuid4().hex}.m4a"
    try:
        await asyncio.to_thread(qp._put, key, data)
    except Exception:
        logger.exception("group voice upload failed")
        raise HTTPException(status_code=502, detail="Couldn't send your voice note. Try again.")
    voice = {"audio_key": key, "audio_url": f"{settings.DO_SPACES_CDN_URL}/{settings.DO_SPACES_BUCKET_NAME}/{key}",
             "duration_ms": int(real), "bytes": len(data)}
    try:
        return await send(db, me_id, gid, voice=voice, client_id=client_id)
    except BaseException:
        await dm._drop_audio(key)
        raise
