"""Groups, safer and livelier (Dec 2026, after the 5 pressure tests in
"Wano Groups: competitors, design and pressure test"). Two switches, both OFF:

"groups_safety" (server; app 2.3.77 shows the new parts):
- Scam strikes count across every group: SCAM_STRIKES flagged messages in a day
  mutes the sender in all their groups for MUTE_HOURS (not just the one group,
  so a scammer can't hop to the next).
- A new member's first day: at most FIRST_DAY_PER_HOUR messages an hour (no
  links or numbers was already the rule).
- Slow mode: admins pick one message per 30 s, 5 min or 1 hour for members.
- Hello card: each group's (up to 3) rules, shown to a new member once.
- New members start on "Mentions and replies" notifications.
- Bulk approve: admins let in every waiting request (or only people they follow).
- Every report gets an answer the reporter can read ("We removed it" / "We
  looked and kept it"), and "This person may be under 18" pauses the account
  from groups until Wano's team looks (a group admin's report, or 2 people's).

"groups_live" (app 2.3.77): reactions (one of six per person), replies, polls
(2-4 answers, 1 or 7 days), one pinned message per group, and "Today in this
group" (what's new since you last looked).

Always (privacy, no switch): a deleted account's group messages lose their
words, voice and votes, it leaves every group, and groups it owned pass on.

Country groups without a build: Admin > Groups > Countries lists countries with
COUNTRY_MIN or more Wano accounts, which group serves each, and makes a new
country group from a language template (en, fr, pt, sw) with a picture drawn
in the Admin page. A group's "countries" decide who sees it under "Near you".
"""

import asyncio
import re
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId
from fastapi import HTTPException

from app.services import groups as g_

SAFETY = "groups_safety"
LIVE = "groups_live"
FIRST_DAY_PER_HOUR = 5
SLOW_CHOICES = (0, 30, 300, 3600)
RULES_MAX, RULE_LEN = 3, 120
DEFAULT_RULES = ["Be kind. No insults, hate or bullying.",
                 "Never send money or codes to anyone here. Wano never asks for money.",
                 "Share Wano videos and moments, not spam or adverts."]
EMOJI = ("\u2764\ufe0f", "\U0001F602", "\U0001F525", "\U0001F44F", "\U0001F62E", "\U0001F64F")
POLL_DAYS = (1, 7)
POLL_Q, POLL_OPT = 200, 60
UNDER_18_REPORTS = 2
COUNTRY_MIN = 20
ANSWERS = {"removed": "Thanks for reporting. We removed it.",
           "kept": "Thanks for reporting. We looked, and it doesn't break Wano's rules, so we kept it."}
PAUSED_TEXT = "Wano's team is checking your account. Groups will be back for you once they're done."

TEMPLATES = {
    "en": {"name": "{country} on Wano",
           "about": "People from {country} at home and abroad: share your town, your music, your food and your moments.",
           "welcome": "Welcome to {country} on Wano! Say hello and tell us where you're watching from. "
                      "Share the videos that feel like home, be kind, and never pay a stranger: Wano never asks for money."},
    "fr": {"name": "{country} sur Wano",
           "about": "Les gens de {country}, au pays et ailleurs : partagez votre ville, votre musique, votre cuisine et vos moments.",
           "welcome": "Bienvenue sur {country} sur Wano ! Dites bonjour et dites-nous d'où vous regardez. "
                      "Partagez les vidéos qui sentent le pays, restez bienveillants, et ne payez jamais un inconnu : Wano ne demande jamais d'argent."},
    "pt": {"name": "{country} no Wano",
           "about": "Gente de {country}, em casa e lá fora: partilhem a vossa cidade, a vossa música, a vossa comida e os vossos momentos.",
           "welcome": "Bem-vindos ao {country} no Wano! Digam olá e contem-nos de onde estão a ver. "
                      "Partilhem os vídeos que sabem a casa, sejam simpáticos e nunca paguem a um desconhecido: o Wano nunca pede dinheiro."},
    "sw": {"name": "{country} kwenye Wano",
           "about": "Watu wa {country} nyumbani na nje ya nchi: shiriki mji wako, muziki wako, chakula chako na matukio yako.",
           "welcome": "Karibu {country} kwenye Wano! Sema habari na utuambie unatazama ukiwa wapi. "
                      "Shiriki video zinazokukumbusha nyumbani, kuwa mwema, na usimlipe mgeni yeyote: Wano haiombi pesa kamwe."},
}


async def on(db, key: str) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, key)


def _now() -> datetime:
    return datetime.utcnow()


# ------------------------------------------------------------------ safety
async def default_notify(db) -> str:
    return "mentions" if await on(db, SAFETY) else "all"


def rules_of(g: dict) -> List[str]:
    r = g.get("rules")
    return [x for x in r if isinstance(x, str)][:RULES_MAX] if isinstance(r, list) and r else list(DEFAULT_RULES)


def clean_rules(rules) -> List[str]:
    if not isinstance(rules, list) or len(rules) > RULES_MAX:
        raise HTTPException(status_code=422, detail=f"Up to {RULES_MAX} rules")
    out = []
    for r in rules:
        t = g_._clean(r, RULE_LEN, "rule", 3)
        from app.services import comment_guard
        if g_._PHONE.search(t) or comment_guard.has_link(t) or "http" in t.lower():
            raise HTTPException(status_code=422, detail="Rules can't have phone numbers or links")
        out.append(t)
    return out


async def before_send(db, g: dict, me: dict, m: dict, now: datetime):
    """Checks that only apply with groups_safety on: a mute across all groups,
    slow mode, and a new member's first-day pace."""
    if not await on(db, SAFETY):
        return
    mu = me.get("groups_muted_until")
    if isinstance(mu, datetime) and mu > now:
        raise HTTPException(status_code=403, detail="You're muted in groups for now")
    if m.get("role") != "member":
        return
    slow = int(g.get("slow_seconds") or 0)
    last = m.get("last_sent")
    if slow and isinstance(last, datetime) and (now - last).total_seconds() < slow:
        wait = int(slow - (now - last).total_seconds()) + 1
        raise HTTPException(status_code=429, detail=f"Slow mode is on: you can post again in {_span(wait)}")
    joined = m.get("joined_at") or now
    if now - joined < timedelta(hours=g_.NEW_MEMBER_HOURS):
        if not await g_._take(db, f"first:{g['_id']}:{me['_id']}", FIRST_DAY_PER_HOUR, 3600):
            raise HTTPException(status_code=429,
                                detail=f"New members can post {FIRST_DAY_PER_HOUR} messages an hour on their first day")


def _span(s: int) -> str:
    if s < 60:
        return f"{s} seconds"
    if s < 3600:
        return f"{(s + 59) // 60} minutes"
    return "an hour"


async def strike_everywhere(db, g: dict, me: dict, now: datetime) -> bool:
    """With groups_safety on: flagged messages are counted across all groups."""
    if not await on(db, SAFETY):
        return False
    n = await db.group_messages.count_documents({"sender_id": me["_id"], "scam": {"$exists": True},
                                                 "created_at": {"$gte": now - timedelta(days=1)}})
    if n >= g_.SCAM_STRIKES:
        until = now + timedelta(hours=g_.MUTE_HOURS)
        await db.users.update_one({"_id": me["_id"]}, {"$set": {"groups_muted_until": until}})
        await db.group_members.update_many({"user_id": me["_id"], "state": "member"}, {"$set": {"muted_until": until}})
        await db.group_reports.update_one(
            {"user_id": me["_id"], "reason": "scam_shield_all", "open": True},
            {"$setOnInsert": {"group_id": g["_id"], "user_id": me["_id"], "reason": "scam_shield_all", "at": now,
                              "auto": True, "open": True, "flagged": n}}, upsert=True)
    return True


async def hello(db, me_id: str, gid: str) -> dict:
    me, g, m = await g_._need(db, gid, me_id)
    await db.group_members.update_one({"_id": m["_id"]}, {"$set": {"hello_ok": True}})
    return {"ok": True}


async def approve_all(db, me_id: str, gid: str, only_following: bool) -> dict:
    me, g, m = await g_._need(db, gid, me_id, admin=True)
    now = _now()
    q = {"group_id": g["_id"], "state": "pending", "asked_at": {"$gte": now - timedelta(days=g_.PENDING_DAYS)}}
    if only_following:
        q["user_id"] = {"$in": [x for x in (me.get("following") or []) if isinstance(x, ObjectId)]}
    rows = await db.group_members.find(q).sort("asked_at", 1).to_list(g_.MAX_MEMBERS)
    notify = await default_notify(db)
    done = 0
    for r in rows:
        if not await g_._add(db, g, r["user_id"], now, notify):
            break
        done += 1
    return {"approved": done, "waiting": len(rows) - done}


# ------------------------------------------------------------------ reports
async def report_person(db, me: dict, g: dict, uid: str, reporter_role: Optional[str]) -> None:
    """"This person may be under 18": with groups_safety on, UNDER_18_REPORTS
    different people's reports (or one from Wano staff) pause them from groups
    until staff look. One group owner alone can't lock someone out."""
    target = g_._oid(uid)
    if target == me["_id"]:
        raise HTTPException(status_code=422, detail="You can't report yourself")
    tm = await g_._member(db, g, target)
    if not tm or tm.get("state") != "member":
        raise HTTPException(status_code=404, detail="Not in this group")
    now = _now()
    await db.group_reports.update_one(
        {"group_id": g["_id"], "user_id": me["_id"], "target_id": target, "reason": "under_18"},
        {"$setOnInsert": {"group_id": g["_id"], "user_id": me["_id"], "target_id": target, "reason": "under_18",
                          "at": now, "open": True}}, upsert=True)
    if not await on(db, SAFETY):
        return
    people = len(await db.group_reports.distinct("user_id", {"target_id": target, "reason": "under_18", "open": True}))
    from app.services import staff
    if staff.is_staff(me) or people >= UNDER_18_REPORTS:
        await db.users.update_one({"_id": target}, {"$set": {"groups_paused": True, "groups_paused_at": now}})


async def mine(db, me_id: str) -> dict:
    """The reports I made and Wano's answer to each."""
    uid = g_._oid(me_id)
    rows = await db.group_reports.find({"user_id": uid, "auto": {"$ne": True}}).sort("at", -1).limit(30).to_list(30)
    names = {x["_id"]: x["name"] async for x in db.groups.find({"_id": {"$in": [r["group_id"] for r in rows]}}, {"name": 1})}
    return {"reports": [{"id": str(r["_id"]), "group": names.get(r["group_id"]), "reason": r.get("reason"),
                         "at": r["at"].isoformat() + "Z", "answered": not r.get("open", True) and bool(r.get("outcome")),
                         "answer": (ANSWERS.get(r.get("outcome")) or None) if r.get("outcome") else None,
                         "note": r.get("note") or None} for r in rows]}


async def answer(db, admin_id: str, rid: str, outcome: str, note: Optional[str]) -> dict:
    if outcome not in ANSWERS:
        raise HTTPException(status_code=422, detail="removed or kept")
    r = await db.group_reports.find_one({"_id": g_._oid(rid)})
    if not r:
        raise HTTPException(status_code=404, detail="Not found")
    now = _now()
    s = {"open": False, "outcome": outcome, "answered_at": now, "answered_by": g_._oid(admin_id)}
    if note:
        s["note"] = " ".join(str(note).split())[:300]
    # every report on the same message or person gets the same answer
    same = {"_id": r["_id"]}
    if r.get("message_id"):
        same = {"message_id": r["message_id"], "open": True}
    elif r.get("target_id"):
        same = {"target_id": r["target_id"], "reason": r.get("reason"), "open": True}
    reporters = {x["user_id"] async for x in db.group_reports.find(same, {"user_id": 1})} | {r["user_id"]}
    await db.group_reports.update_many(same, {"$set": s})
    await db.group_reports.update_one({"_id": r["_id"]}, {"$set": s})
    if outcome == "kept" and r.get("message_id"):  # hidden by gang-reporting: Wano kept it, so it shows again
        await db.group_messages.update_one({"_id": r["message_id"], "removed_by_wano": {"$ne": True}},
                                           {"$unset": {"hidden": ""}})
    if outcome == "removed" and r.get("message_id"):
        gone = await db.group_messages.find_one_and_update({"_id": r["message_id"]},
                                                           {"$set": {"hidden": True, "removed_by_wano": True},
                                                            "$unset": {"media": ""}})
        if gone and gone.get("media"):
            from app.services import chat_media as cm
            await cm.drop(gone["media"])
    if r.get("reason") == "under_18" and r.get("target_id") and outcome == "kept":
        await db.users.update_one({"_id": r["target_id"]}, {"$unset": {"groups_paused": "", "groups_paused_at": ""}})
    if await on(db, SAFETY):
        await _tell(db, list(reporters), ANSWERS[outcome])
    return {"ok": True}


async def _tell(db, uids, text: str):
    from app.services import growth_notifications as gn
    try:
        for uid in set(uids):
            u = await db.users.find_one({"_id": uid}, {"expo_push_tokens": 1})
            for t in gn._tokens(u or {}):
                await gn._send_one(t, text, {"type": "group_report_answer"}, "Your report")
    except Exception:
        g_.logger.exception("groups: report answer push failed")


# ------------------------------------------------------------------ deleted accounts
async def forget_user(db, uid) -> dict:
    """A deleted account: its group messages lose words, voice notes and polls,
    its reactions and votes go, it leaves every group, owned groups pass on."""
    uid = uid if isinstance(uid, ObjectId) else ObjectId(str(uid))
    from app.services import messages as dm
    n = 0
    from app.services import chat_media as cm
    async for m in db.group_messages.find({"sender_id": uid, "deleted": {"$ne": True}}, {"voice": 1, "media": 1}):
        await db.group_messages.update_one({"_id": m["_id"]}, {"$set": {"deleted": True, "deleted_by": uid},
                                                               "$unset": {"text": "", "voice": "", "poll": "",
                                                                          "media": "", "event": ""}})
        if m.get("media"):
            await cm.drop(m["media"])
        key = (m.get("voice") or {}).get("audio_key")
        if key:
            try:
                await dm._drop_audio(key)
            except Exception:
                pass
        n += 1
    # their photos and videos in DMs go too (2.3.78): the words of DMs stay as before, the files don't
    async for m in db.messages.find({"sender_id": uid, "media": {"$exists": True}}, {"media": 1}):
        await db.messages.update_one({"_id": m["_id"]}, {"$unset": {"media": ""}, "$set": {"unsent": True}})
        await cm.drop(m["media"])
    k = str(uid)
    await db.group_messages.update_many({f"reactions.{k}": {"$exists": True}}, {"$unset": {f"reactions.{k}": ""}})
    await db.group_messages.update_many({f"poll.votes.{k}": {"$exists": True}}, {"$unset": {f"poll.votes.{k}": ""}})
    left = 0
    async for mem in db.group_members.find({"user_id": uid}):
        await db.group_members.delete_one({"_id": mem["_id"]})
        if mem.get("state") == "member":
            left += 1
            await db.groups.update_one({"_id": mem["group_id"]}, {"$inc": {"members_count": -1}})
            if mem.get("role") == "owner":
                await g_._hand_over(db, mem["group_id"])
    return {"messages": n, "groups": left}


# ------------------------------------------------------------------ live: reactions, polls, pin, today
async def _live(db):
    if not await on(db, LIVE):
        raise HTTPException(status_code=404, detail="Not found")


async def react(db, me_id: str, gid: str, mid: str, emoji: Optional[str]) -> dict:
    await _live(db)
    me, g, m = await g_._need(db, gid, me_id)
    msg = await db.group_messages.find_one({"_id": g_._oid(mid), "group_id": g["_id"], "deleted": {"$ne": True},
                                            "hidden": {"$ne": True}})
    if not msg:
        raise HTTPException(status_code=404, detail="Not found")
    k = f"reactions.{me['_id']}"
    if emoji:
        if emoji not in EMOJI:
            raise HTTPException(status_code=422, detail="Pick one of the six reactions")
        await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {k: emoji}})
    else:
        await db.group_messages.update_one({"_id": msg["_id"]}, {"$unset": {k: ""}})
    return await g_._one(db, await db.group_messages.find_one({"_id": msg["_id"]}), me["_id"])


def clean_poll(poll) -> dict:
    if not isinstance(poll, dict):
        raise HTTPException(status_code=422, detail="Add a question")
    q = g_._clean(poll.get("question"), POLL_Q, "question", 2)
    opts = poll.get("options")
    if not isinstance(opts, list) or not 2 <= len(opts) <= 4:
        raise HTTPException(status_code=422, detail="Add 2 to 4 answers")
    opts = [g_._clean(o, POLL_OPT, "answer", 1) for o in opts]
    if len({o.lower() for o in opts}) != len(opts):
        raise HTTPException(status_code=422, detail="Each answer must be different")
    days = poll.get("days", 1)
    if days not in POLL_DAYS:
        raise HTTPException(status_code=422, detail="Polls close after 1 or 7 days")
    for t in [q, *opts]:
        if g_.scam_reason(t) or "http" in t.lower():
            raise HTTPException(status_code=422, detail="That poll breaks Wano's rules")
    return {"question": q, "options": opts, "closes_at": _now() + timedelta(days=days), "votes": {}}


async def vote(db, me_id: str, gid: str, mid: str, option: Optional[int]) -> dict:
    await _live(db)
    me, g, m = await g_._need(db, gid, me_id)
    msg = await db.group_messages.find_one({"_id": g_._oid(mid), "group_id": g["_id"], "kind": "poll",
                                            "deleted": {"$ne": True}, "hidden": {"$ne": True}})
    if not msg or not isinstance(msg.get("poll"), dict):
        raise HTTPException(status_code=404, detail="Not found")
    if msg["poll"]["closes_at"] <= _now():
        raise HTTPException(status_code=409, detail="This poll has closed")
    k = f"poll.votes.{me['_id']}"
    if option is None:
        await db.group_messages.update_one({"_id": msg["_id"]}, {"$unset": {k: ""}})
    else:
        if not isinstance(option, int) or not 0 <= option < len(msg["poll"]["options"]):
            raise HTTPException(status_code=422, detail="Pick one of the answers")
        await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {k: option}})
    return await g_._one(db, await db.group_messages.find_one({"_id": msg["_id"]}), me["_id"])


def poll_out(p: dict, me: ObjectId) -> Optional[dict]:
    if not isinstance(p, dict):
        return None
    votes = {k: v for k, v in (p.get("votes") or {}).items() if isinstance(v, int)}
    counts = [0] * len(p.get("options") or [])
    for v in votes.values():
        if 0 <= v < len(counts):
            counts[v] += 1
    closes = p.get("closes_at")
    return {"question": p.get("question"), "options": [{"text": t, "votes": counts[i]} for i, t in enumerate(p["options"])],
            "total": sum(counts), "mine": votes.get(str(me)), "closes_at": closes.isoformat() + "Z" if closes else None,
            "closed": bool(closes and closes <= _now())}


def reactions_out(r, me: ObjectId) -> Optional[dict]:
    if not isinstance(r, dict) or not r:
        return None
    counts = {}
    for e in r.values():
        if e in EMOJI:
            counts[e] = counts.get(e, 0) + 1
    return {"counts": [{"emoji": e, "n": counts[e]} for e in EMOJI if e in counts], "mine": r.get(str(me))}


async def pin(db, me_id: str, gid: str, mid: Optional[str]) -> dict:
    await _live(db)
    me, g, m = await g_._need(db, gid, me_id, admin=True)
    if mid:
        msg = await db.group_messages.find_one({"_id": g_._oid(mid), "group_id": g["_id"], "deleted": {"$ne": True},
                                                "hidden": {"$ne": True}})
        if not msg:
            raise HTTPException(status_code=404, detail="Not found")
        await db.groups.update_one({"_id": g["_id"]}, {"$set": {"pinned_id": msg["_id"], "pinned_by": me["_id"]}})
    else:
        await db.groups.update_one({"_id": g["_id"]}, {"$unset": {"pinned_id": "", "pinned_by": ""}})
    return {"pinned": mid or None}


async def pinned(db, g: dict, me: ObjectId) -> Optional[dict]:
    pid = g.get("pinned_id")
    if not isinstance(pid, ObjectId) or not await on(db, LIVE):
        return None
    msg = await db.group_messages.find_one({"_id": pid, "deleted": {"$ne": True}, "hidden": {"$ne": True}})
    return await g_._one(db, msg, me) if msg else None


def _score(m: dict) -> int:
    r = len(m.get("reactions") or {}) if isinstance(m.get("reactions"), dict) else 0
    v = len((m.get("poll") or {}).get("votes") or {}) if isinstance(m.get("poll"), dict) else 0
    return r * 2 + v + (3 if m.get("kind") == "post" else 0)


async def today(db, me_id: str, gid: str) -> dict:
    """What's new since I last looked: how many, where to jump to, and the 3
    messages people liked most (by reactions, votes, shared videos)."""
    await _live(db)
    me, g, m = await g_._need(db, gid, me_id)
    since = m.get("last_read") or m.get("joined_at") or _now()
    q = {"group_id": g["_id"], "created_at": {"$gt": since}, "deleted": {"$ne": True}, "hidden": {"$ne": True},
         "sender_id": {"$ne": me["_id"]}}
    new = await db.group_messages.count_documents(q)
    first = await db.group_messages.find(q, {"_id": 1}).sort("_id", 1).limit(1).to_list(1)
    window = q if new else {**q, "created_at": {"$gt": _now() - timedelta(days=1)}}
    blocked = g_._ids(me.get("blocked_users"))
    rows = [r for r in await db.group_messages.find(window).sort("_id", -1).limit(300).to_list(300)
            if r["sender_id"] not in blocked and r.get("scam") is None]
    rows.sort(key=_score, reverse=True)
    top = [await g_._one(db, r, me["_id"]) for r in rows[:3] if _score(r) > 0]
    return {"new": new, "first_unread": str(first[0]["_id"]) if first else None, "top": top}


# ------------------------------------------------------------------ countries (Admin)
_CC = re.compile(r"^[A-Z]{2}$")


def _ccs(v) -> List[str]:
    out = []
    for c in v or []:
        c = str(c).strip().upper()
        if not _CC.match(c):
            raise HTTPException(status_code=422, detail=f"{c!r} isn't a 2-letter country code")
        if c not in out:
            out.append(c)
    return out


async def serving(db) -> dict:
    """cc -> the active starter group that serves it (its countries field, then
    the built-in names for groups made before countries existed)."""
    out = {}
    by_name = {}
    async for g in db.groups.find({"starter": True, "state": "active"}):
        if isinstance(g.get("countries"), list):   # set in Admin: that list decides
            for c in g["countries"]:
                out.setdefault(c, g)
        else:
            by_name[g["name_lower"]] = g
    for c, name in g_.STARTER_BY_COUNTRY.items():
        if c not in out and name.lower() in by_name:
            out[c] = by_name[name.lower()]
    return out


async def countries(db, minimum: int = COUNTRY_MIN) -> dict:
    counts = {}
    async for r in db.users.aggregate([{"$match": {"is_active": True}},
                                       {"$group": {"_id": "$localization.country", "n": {"$sum": 1}}}]):
        c = str(r["_id"] or "").strip().upper()
        if _CC.match(c):
            counts[c] = counts.get(c, 0) + r["n"]
    serves = await serving(db)
    rows = [{"cc": c, "people": n,
             "group": ({"id": str(serves[c]["_id"]), "name": serves[c]["name"], "photo": serves[c].get("photo"),
                        "members": int(serves[c].get("members_count") or 0)} if c in serves else None)}
            for c, n in counts.items() if n >= minimum or c in serves]
    rows.sort(key=lambda r: (r["group"] is not None, -r["people"]))
    return {"countries": rows, "minimum": minimum, "templates": TEMPLATES}


async def make_country(db, admin_id: str, *, cc: str, name: str, about: str, welcome: str,
                       photo: Optional[str] = None, extra: Optional[list] = None) -> dict:
    from app.services import comment_guard, nudity_check
    ccs = _ccs([cc, *(extra or [])])
    serves = await serving(db)
    taken = [c for c in ccs if c in serves]
    if taken:
        raise HTTPException(status_code=409, detail=f"{taken[0]} already has {serves[taken[0]]['name']}")
    n = g_._clean(name, g_.NAME_MAX, "name", g_.NAME_MIN)
    a = g_._clean(about, g_.ABOUT_MAX, "description", 10)
    w = g_._clean(welcome, g_.TEXT_MAX, "message", 10)
    if comment_guard.has_blocked_word(f"{n} {a} {w}", await g_._words(db)) or g_.scam_reason(n) or g_.scam_reason(a) \
            or g_.scam_reason(w) == "money":
        raise HTTPException(status_code=422, detail="That text breaks Wano's rules (the scam shield would flag it)")
    if photo and not nudity_check.allowed(photo):
        raise HTTPException(status_code=422, detail="Use a picture uploaded to Wano")
    if await db.groups.find_one({"name_lower": n.lower(), "state": "active"}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="A group with that name already exists")
    owner = await db.users.find_one({"official": True, "is_active": True}, {"_id": 1}, sort=[("_id", 1)])
    if not owner:
        raise HTTPException(status_code=409, detail="No official Wano Team account is set")
    now = _now()
    grp = {"name": n, "about": a, "topic": "other", "place_id": None, "join_mode": "open", "listed": True,
           "owner_id": owner["_id"], "members_count": 1, "created_at": now, "state": "active", "verified": True,
           "invite_code": g_._code(), "invite_on": True, "admins_only_post": False, "links_off": False,
           "name_lower": n.lower(), "starter": True, "made_by": g_._oid(admin_id), "countries": ccs}
    if photo:
        grp.update({"photo": photo, "photo_by": g_._oid(admin_id), "photo_at": now})
    grp["_id"] = (await db.groups.insert_one(grp)).inserted_id
    await db.group_members.insert_one({"_id": f"{grp['_id']}:{owner['_id']}", "group_id": grp["_id"],
                                       "user_id": owner["_id"], "role": "owner", "state": "member",
                                       "joined_at": now, "notify": "all", "last_read": now})
    msg = {"group_id": grp["_id"], "sender_id": owner["_id"], "created_at": now, "role": "owner", "kind": "text",
           "text": w, "reports": [], "client_id": None}
    msg["_id"] = (await db.group_messages.insert_one(msg)).inserted_id
    await db.groups.update_one({"_id": grp["_id"]}, {"$set": {"pinned_id": msg["_id"]}})
    if photo:
        g_._check_photo_soon(db, grp["_id"], photo)
    return {"id": str(grp["_id"]), "name": n, "countries": ccs, "link": g_._link(grp)}


async def set_countries(db, gid: str, ccs) -> dict:
    g = await db.groups.find_one({"_id": g_._oid(gid), "starter": True})
    if not g:
        raise HTTPException(status_code=404, detail="Only Wano's own groups serve countries")
    ccs = _ccs(ccs)
    serves = await serving(db)
    taken = [c for c in ccs if c in serves and serves[c]["_id"] != g["_id"]]
    if taken:
        raise HTTPException(status_code=409, detail=f"{taken[0]} already has {serves[taken[0]]['name']}")
    await db.groups.update_one({"_id": g["_id"]}, {"$set": {"countries": ccs}})
    return {"id": gid, "countries": ccs}


# ================================================================== 2.3.78 ("groups_more", OFF)
# Mentions with limits, edit, forward (5 chats at most, "Shared many times"),
# "Not confirmed", events with "I'm going" and a reminder, the media tab,
# search, the weekly admin card; Wano's weekly prompt ("groups_prompt") and the
# daily round-up for quiet members ("groups_roundup") run in groups_loop.
MORE = "groups_more"
PROMPT = "groups_prompt"
ROUNDUP = "groups_roundup"
MENTIONS_MAX = 5
EDIT_MINUTES, EDITS_MAX = 15, 5
FORWARD_TO_MAX = 5
FORWARD_MANY = 5
EVENT_TITLE, EVENT_PLACE = 100, 120
_MENTION = re.compile(r"@([A-Za-z0-9_.]{2,30})")
_EVERYONE = re.compile(r"@(everyone|all)\b", re.I)


async def check_mentions(db, text, m: dict):
    """Members: up to MENTIONS_MAX people a message; @everyone / @all only for admins."""
    if not isinstance(text, str) or "@" not in text or not await on(db, MORE):
        return
    admin = m.get("role") in ("owner", "admin")
    if _EVERYONE.search(text) and not admin:
        raise HTTPException(status_code=403, detail="Only admins can mention everyone")
    names = {n.lower() for n in _MENTION.findall(text) if n.lower() not in ("everyone", "all")}
    if len(names) > MENTIONS_MAX and not admin:
        raise HTTPException(status_code=422, detail=f"Mention up to {MENTIONS_MAX} people in one message")


def clean_event(e, admin: bool) -> dict:
    from app.services import comment_guard
    if not isinstance(e, dict):
        raise HTTPException(status_code=422, detail="Add the event's name and time")
    title = g_._clean(e.get("title"), EVENT_TITLE, "event name", 3)
    place = g_._clean(e.get("place"), EVENT_PLACE, "place", 0) if e.get("place") else ""
    link = e.get("link") or ""
    try:
        starts = datetime.fromisoformat(str(e.get("starts_at")).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        raise HTTPException(status_code=422, detail="Pick a date and time")
    now = _now()
    if not (now - timedelta(minutes=5) <= starts <= now + timedelta(days=365)):
        raise HTTPException(status_code=422, detail="Pick a time in the next year")
    for t in (title, place):
        if t and (g_.scam_reason(t) or comment_guard.has_link(t)):
            raise HTTPException(status_code=422, detail="Events can't ask for money, numbers or links")
    if link:
        if not admin:
            raise HTTPException(status_code=403, detail="Only admins can add a link to an event")
        if not isinstance(link, str) or not link.startswith("https://") or len(link) > 300 or g_.scam_reason(link):
            raise HTTPException(status_code=422, detail="That link can't be used")
    return {"title": title, "place": place, "link": link or None, "starts_at": starts, "going": {}}


def event_out(e, me: ObjectId) -> Optional[dict]:
    if not isinstance(e, dict):
        return None
    going = e.get("going") or {}
    st = e.get("starts_at")
    return {"title": e.get("title"), "place": e.get("place") or None, "link": e.get("link"),
            "starts_at": st.isoformat() + "Z" if isinstance(st, datetime) else None,
            "going": sum(1 for v in going.values() if v), "mine": bool(going.get(str(me))),
            "past": isinstance(st, datetime) and st < _now()}


async def _more(db):
    if not await on(db, MORE):
        raise HTTPException(status_code=404, detail="Not found")


async def going(db, me_id: str, gid: str, mid: str, yes: bool) -> dict:
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id)
    msg = await db.group_messages.find_one({"_id": g_._oid(mid), "group_id": g["_id"], "kind": "event",
                                            "deleted": {"$ne": True}, "hidden": {"$ne": True}})
    if not msg:
        raise HTTPException(status_code=404, detail="Not found")
    k = f"event.going.{me['_id']}"
    await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {k: True}} if yes else {"$unset": {k: ""}})
    return await g_._one(db, await db.group_messages.find_one({"_id": msg["_id"]}), me["_id"])


async def edit(db, me_id: str, gid: str, mid: str, text) -> dict:
    """Your own text (or caption) for EDIT_MINUTES, EDITS_MAX times; the original kept privately for reports."""
    from app.services import comment_guard
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id)
    msg = await db.group_messages.find_one({"_id": g_._oid(mid), "group_id": g["_id"], "sender_id": me["_id"],
                                            "deleted": {"$ne": True}, "hidden": {"$ne": True}})
    if not msg or msg.get("kind") not in ("text", "photo", "clip", "post"):
        raise HTTPException(status_code=404, detail="Not found")
    now = _now()
    mu = m.get("muted_until")
    if isinstance(mu, datetime) and mu > now:
        raise HTTPException(status_code=403, detail="You're muted in this group for now")
    if msg["created_at"] < now - timedelta(minutes=EDIT_MINUTES) or len(msg.get("edits") or []) >= EDITS_MAX:
        raise HTTPException(status_code=409, detail=f"Messages can be edited for {EDIT_MINUTES} minutes")
    t = g_._clean(text, g_.TEXT_MAX, "message")
    new = (now - (m.get("joined_at") or now)) < timedelta(hours=g_.NEW_MEMBER_HOURS) and m["role"] == "member"
    if comment_guard.has_link(t) and ((g.get("links_off") and m["role"] == "member") or new):
        raise HTTPException(status_code=403, detail="Links can't be added here")
    if new and g_._PHONE.search(t):
        raise HTTPException(status_code=403, detail="New members can share numbers after 24 hours")
    await check_mentions(db, t, m)
    s = {"text": t, "edited_at": now}
    why = g_.scam_reason(t)
    if why and not msg.get("scam"):
        s["scam"] = {"reason": why, "label": "Be careful: this message asks for money or personal contact. "
                                             "Wano never asks for money in groups."}
    await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": s, "$push": {"edits": {"text": msg.get("text"), "at": now}}})
    if why and not msg.get("scam"):
        await strike_everywhere(db, g, me, now) or await g_._strike(db, g, me, m, now)
    return await g_._one(db, await db.group_messages.find_one({"_id": msg["_id"]}), me["_id"])


async def forward(db, me_id: str, gid: str, mid: str, to_groups: List[str], to_chats: List[str]) -> dict:
    """To at most FORWARD_TO_MAX chats; copies say "Forwarded", and "Shared many times" once a message has
    travelled FORWARD_MANY hops. Photos are shared, not copied (deleting the original removes them everywhere)."""
    from app.services import messages as dm
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id)
    targets = list(dict.fromkeys(to_groups or [])), list(dict.fromkeys(to_chats or []))
    if not 1 <= len(targets[0]) + len(targets[1]) <= FORWARD_TO_MAX:
        raise HTTPException(status_code=422, detail=f"Forward to 1 to {FORWARD_TO_MAX} chats")
    msg = await db.group_messages.find_one({"_id": g_._oid(mid), "group_id": g["_id"], "deleted": {"$ne": True},
                                            "hidden": {"$ne": True}})
    if not msg or msg.get("kind") not in ("text", "post", "photo", "clip") or msg.get("scam"):
        raise HTTPException(status_code=404, detail="This message can't be forwarded")
    chain = int(msg.get("forward_chain") or 0) + 1
    await db.group_messages.update_one({"_id": msg["_id"]}, {"$inc": {"forwarded_count": 1}})
    sent = 0
    for tg in targets[0]:
        tme, tgrp, tm = await g_._need(db, tg, me_id)
        if tgrp["_id"] == g["_id"]:
            continue
        doc = {"group_id": tgrp["_id"], "sender_id": me["_id"], "created_at": _now(), "role": tm["role"],
               "client_id": None, "reports": [], "kind": msg["kind"], "forwarded": True, "forward_chain": chain,
               "forwarded_from": msg["_id"]}
        for k in ("text", "post_id"):
            if msg.get(k):
                doc[k] = msg[k]
        if msg.get("media"):
            doc["media"] = [{**i, "borrowed": True} for i in msg["media"]]
        if g_.scam_reason(doc.get("text") or ""):
            continue
        if tgrp.get("admins_only_post") and tm["role"] == "member":
            continue
        mu = tm.get("muted_until")
        if isinstance(mu, datetime) and mu > _now():
            continue
        if doc.get("media") and tm["role"] == "member" and \
                _now() - (tm.get("joined_at") or _now()) < timedelta(hours=g_.NEW_MEMBER_HOURS):
            continue                       # the day-one rule holds for forwarded photos too
        if doc.get("text") and tm["role"] == "member" and _now() - (tm.get("joined_at") or _now()) < \
                timedelta(hours=g_.NEW_MEMBER_HOURS) and (g_._PHONE.search(doc["text"]) or "http" in doc["text"].lower()):
            continue
        await db.group_messages.insert_one(doc)
        g_._push_later(db, tgrp, me, doc)
        sent += 1
    for cid in targets[1]:
        if msg.get("media"):
            await dm.send_media_items(db, me_id, cid, [{**i, "borrowed": True} for i in msg["media"]],
                                      msg.get("text"), forwarded=chain)
        else:
            await dm.send(db, me_id, cid, msg.get("text") or None, str(msg["post_id"]) if msg.get("post_id") else None, None)
        sent += 1
    return {"sent": sent}


async def flag(db, me_id: str, gid: str, mid: str, not_confirmed: bool) -> dict:
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id, admin=True)
    r = await db.group_messages.update_one({"_id": g_._oid(mid), "group_id": g["_id"]},
                                           {"$set": {"not_confirmed": True, "flagged_by": me["_id"]}} if not_confirmed
                                           else {"$unset": {"not_confirmed": "", "flagged_by": ""}})
    if not r.matched_count:
        raise HTTPException(status_code=404, detail="Not found")
    return {"not_confirmed": not_confirmed}


async def media_page(db, me_id: str, gid: str, before: Optional[str] = None, limit: int = 60) -> dict:
    """The media tab: photos, videos and shared Wano posts, newest first."""
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id)
    from app.services import chat_media as cm
    q = {"group_id": g["_id"], "kind": {"$in": ["photo", "clip", "post"]}, "deleted": {"$ne": True}, "hidden": {"$ne": True}}
    if before:
        q["_id"] = {"$lt": g_._oid(before)}
    blocked = g_._ids(me.get("blocked_users"))
    rows = [r for r in await db.group_messages.find(q).sort("_id", -1).limit(limit).to_list(limit) if r["sender_id"] not in blocked]
    posts = await g_._posts_for(db, [r.get("post_id") for r in rows])
    items = []
    for r in rows:
        if r.get("media"):
            for i in cm.out(r["media"]) or []:
                items.append({"message_id": str(r["_id"]), **i})
        elif r.get("post_id") in posts:
            p = posts[r["post_id"]]
            items.append({"message_id": str(r["_id"]), "type": "post", "post_id": p["id"], "thumb": p["thumbnail"]})
    return {"items": items, "more": len(rows) == limit, "next_before": str(rows[-1]["_id"]) if rows else None}


PREVIEW_MAX = 6


async def preview(db, me_id: str, gid: str) -> dict:
    """2.3.78 ("groups_polish"): before joining, the Wano videos lately shared in a
    listed group (public posts only, never messages, names of members or photos),
    so people see what they'd be joining."""
    me = await g_._adult(db, me_id)
    g = await g_._group(db, gid)
    m = await g_._member(db, g, me["_id"])
    if not g.get("listed", True) and not (m and m.get("state") == "member"):
        raise HTTPException(status_code=404, detail="Not found")
    blocked = g_._ids(me.get("blocked_users")) | g_._ids(me.get("blocked_by"))
    seen, ids = set(), []
    async for r in db.group_messages.find({"group_id": g["_id"], "kind": "post", "deleted": {"$ne": True},
                                           "hidden": {"$ne": True}}, {"post_id": 1}).sort("_id", -1).limit(40):
        p = r.get("post_id")
        if isinstance(p, ObjectId) and p not in seen:
            seen.add(p)
            ids.append(p)
    posts = await g_._posts_for(db, ids)
    out = []
    for p in ids:
        v = posts.get(p)
        if not v:
            continue
        c = (await db.videos.find_one({"_id": p}, {"creator_id": 1}) or {}).get("creator_id")
        if c in blocked:
            continue
        out.append({"id": v["id"], "thumbnail": v["thumbnail"], "seconds": v.get("seconds"),
                    "creator": (v.get("creator") or {}).get("username")})
        if len(out) >= PREVIEW_MAX:
            break
    return {"videos": out}


async def search(db, me_id: str, gid: str, q: str) -> dict:
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id)
    q = " ".join((q or "").split())[:60]
    if len(q) < 2:
        return {"messages": [], "members": []}
    rx = {"$regex": re.escape(q), "$options": "i"}
    blocked = g_._ids(me.get("blocked_users"))
    rows = [r for r in await db.group_messages.find({"group_id": g["_id"], "text": rx, "deleted": {"$ne": True},
                                                     "hidden": {"$ne": True}}).sort("_id", -1).limit(30).to_list(30)
            if r["sender_id"] not in blocked]
    msgs = [await g_._one(db, r, me["_id"]) for r in rows]
    ids = [x["user_id"] async for x in db.group_members.find({"group_id": g["_id"], "state": "member"}, {"user_id": 1})]
    people = await db.users.find({"_id": {"$in": ids}, "$or": [{"username": rx}, {"display_name": rx}]},
                                 {"username": 1, "display_name": 1, "profile_picture": 1}).limit(20).to_list(20)
    return {"messages": msgs, "members": [{"id": str(p["_id"]), "username": p.get("username"),
                                           "display_name": p.get("display_name"),
                                           "profile_picture": p.get("profile_picture")} for p in people]}


async def card(db, me_id: str, gid: str) -> dict:
    """The admins' week: new and active members, posts, reports handled, the top post, one suggestion."""
    await _more(db)
    me, g, m = await g_._need(db, gid, me_id, admin=True)
    week = _now() - timedelta(days=7)
    new = await db.group_members.count_documents({"group_id": g["_id"], "state": "member", "joined_at": {"$gte": week}})
    rows = await db.group_messages.find({"group_id": g["_id"], "created_at": {"$gte": week}, "deleted": {"$ne": True}},
                                        {"sender_id": 1, "kind": 1, "reactions": 1, "poll": 1, "text": 1, "media": 1,
                                         "event": 1, "post_id": 1}).to_list(5000)
    active = len({r["sender_id"] for r in rows})
    videos = sum(1 for r in rows if r.get("kind") in ("post", "clip"))
    handled = await db.group_reports.count_documents({"group_id": g["_id"], "answered_at": {"$gte": week}})
    top = max(rows, key=_score, default=None)
    if not rows:
        tip = "Nobody posted this week: start with a poll or a question."
    elif not videos:
        tip = "No videos this week: share a Wano video to get people talking."
    elif new and active < 3:
        tip = "New people joined: welcome them by name."
    else:
        tip = "Pin the best post of the week so new members see it."
    return {"new_members": new, "active_members": active, "messages": len(rows), "videos": videos,
            "reports_handled": handled, "top": (await g_._one(db, top, me["_id"])) if top and _score(top) else None,
            "tip": tip}


# ------------------------------------------------------------------ the loop: reminders, prompts, round-ups
PROMPTS = {
    "country": ["What did you eat today? Show us.", "Which song is playing everywhere where you are right now?",
                "Show us your street this week.", "What's one word from home that people abroad always get wrong?",
                "Best market in your town, and what to buy there?", "Who's the funniest creator from home right now?"],
    "home_abroad": ["What do you miss most from home this week?", "Where do you find food from home where you live?",
                    "One tip for someone who just arrived where you live?", "Show us your city this week."],
    "football": ["Who's your player of the week?", "Prediction for the next big match?", "Best goal you saw this week?"],
    "music": ["Which new song are you playing on repeat?", "One song everyone should hear this week?",
              "Show us your best dance move this week."],
    "other": ["What made you smile this week?", "Share a video that feels like home.", "What are you watching on Wano TV?"],
}


def _prompt_for(g: dict, week: int) -> str:
    if g.get("countries") or (g.get("starter") and g.get("topic") == "other" and g.get("name") not in g_.STARTERS_FOR_EVERYONE):
        kind = "country"
    else:
        kind = g.get("topic") if g.get("topic") in PROMPTS else "other"
    lst = PROMPTS.get(kind) or PROMPTS["other"]
    return lst[week % len(lst)]


async def _official(db) -> Optional[dict]:
    return await db.users.find_one({"official": True, "is_active": True}, {"_id": 1, "username": 1}, sort=[("_id", 1)])


async def weekly_prompts(db, now: Optional[datetime] = None) -> int:
    """Monday: Wano asks each of its own groups one question (groups_prompt)."""
    now = now or _now()
    if not await on(db, PROMPT):
        return 0
    week = int(now.strftime("%G%V"))
    owner = await _official(db)
    if not owner:
        return 0
    n = 0
    async for g in db.groups.find({"starter": True, "state": "active", "last_prompt_week": {"$ne": week}}):
        text = f"Question of the week: {_prompt_for(g, week)}"
        doc = {"group_id": g["_id"], "sender_id": owner["_id"], "created_at": now, "role": "owner", "kind": "text",
               "text": text, "reports": [], "client_id": None, "prompt": True}
        await db.group_messages.insert_one(doc)
        await db.groups.update_one({"_id": g["_id"]}, {"$set": {"last_prompt_week": week}})
        g_._push_later(db, g, owner, doc)
        n += 1
    return n


async def event_reminders(db, now: Optional[datetime] = None) -> int:
    """An hour before an event, the people going get one notification."""
    from app.services import growth_notifications as gn
    now = now or _now()
    if not await on(db, MORE):
        return 0
    n = 0
    async for msg in db.group_messages.find({"kind": "event", "deleted": {"$ne": True}, "reminded": {"$ne": True},
                                             "event.starts_at": {"$gte": now, "$lte": now + timedelta(hours=1)}}):
        await db.group_messages.update_one({"_id": msg["_id"]}, {"$set": {"reminded": True}})
        g = await db.groups.find_one({"_id": msg["group_id"], "state": "active"}, {"name": 1})
        if not g:
            continue
        for uid, yes in ((msg.get("event") or {}).get("going") or {}).items():
            if not yes or not ObjectId.is_valid(uid):
                continue
            u = await db.users.find_one({"_id": ObjectId(uid)}, {"expo_push_tokens": 1})
            for t in gn._tokens(u or {}):
                await gn._send_one(t, f"Starting soon: {msg['event'].get('title')}", {"type": "group_message",
                                   "group_id": str(g["_id"])}, g["name"])
            n += 1
    return n


async def roundups(db, now: Optional[datetime] = None) -> int:
    """Once a day (from 17:00 UTC): members on "Mentions" hear how much they missed, at most once a day."""
    from app.services import growth_notifications as gn
    now = now or _now()
    if not await on(db, ROUNDUP) or now.hour < 17:
        return 0
    n = 0
    async for mem in db.group_members.find({"state": "member", "notify": "mentions",
                                            "$or": [{"roundup_at": {"$exists": False}},
                                                    {"roundup_at": {"$lte": now - timedelta(hours=20)}}]}).limit(2000):
        since = max(mem.get("last_read") or now, now - timedelta(days=1))
        new = await db.group_messages.count_documents({"group_id": mem["group_id"], "created_at": {"$gt": since},
                                                        "sender_id": {"$ne": mem["user_id"]}, "deleted": {"$ne": True}})
        await db.group_members.update_one({"_id": mem["_id"]}, {"$set": {"roundup_at": now}})
        if new < 3:
            continue
        g = await db.groups.find_one({"_id": mem["group_id"], "state": "active"}, {"name": 1})
        u = await db.users.find_one({"_id": mem["user_id"]}, {"expo_push_tokens": 1})
        if not g:
            continue
        for t in gn._tokens(u or {}):
            await gn._send_one(t, f"{new} new messages today", {"type": "group_message", "group_id": str(g["_id"])}, g["name"])
        n += 1
    return n


class GroupsLoop:
    def __init__(self):
        self._task: Optional[asyncio.Task] = None

    async def _run(self):
        from app.core.database import get_database
        while True:
            db = get_database()
            for job in (event_reminders, weekly_prompts, roundups):
                try:
                    await job(db)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    g_.logger.exception("groups loop: %s failed", job.__name__)
            await asyncio.sleep(300)

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None


groups_loop = GroupsLoop()


# ------------------------------------------------------------------ Wano Team posts
async def _team_in(db, gid: str):
    """Wano Team's place in one of Wano's groups: groups run by @WanoTeam, or by a
    Wano staff account (then @WanoTeam joins as an admin the first time). Never a
    member's group."""
    from app.services import staff
    g = await db.groups.find_one({"_id": g_._oid(gid), "state": "active"})
    if not g:
        raise HTTPException(status_code=404, detail="Not found")
    team = await db.users.find_one({"official": True, "is_active": True}, {"_id": 1}, sort=[("_id", 1)])
    if not team:
        raise HTTPException(status_code=409, detail="No official Wano Team account is set")
    if g.get("owner_id") != team["_id"]:
        owner = await db.users.find_one({"_id": g.get("owner_id"), "is_active": {"$ne": False}},
                                        {"staff_role": 1, "user_type": 1, "official": 1})
        if not owner or not (owner.get("official") or staff.is_staff(owner)):
            raise HTTPException(status_code=409, detail="Only Wano's own groups (run by @WanoTeam or Wano staff)")
        mid = f"{g['_id']}:{team['_id']}"
        m = await db.group_members.find_one({"_id": mid})
        if not m or m.get("state") != "member" or m.get("role") not in ("owner", "admin"):
            now = g_._now()
            await db.group_members.update_one(
                {"_id": mid},
                {"$set": {"group_id": g["_id"], "user_id": team["_id"], "role": "admin", "state": "member",
                          "joined_at": (m or {}).get("joined_at") or now, "notify": "mentions"},
                 "$setOnInsert": {"last_read": now}}, upsert=True)
            if not m or m.get("state") != "member":
                await db.groups.update_one({"_id": g["_id"]}, {"$inc": {"members_count": 1}})
    return str(team["_id"])


async def post_as_team(db, gid: str, text: Optional[str], photos: list, client_id: Optional[str] = None,
                       post_id: Optional[str] = None) -> dict:
    """Admin > Groups: a post in one of Wano's own groups, sent as @WanoTeam with every
    usual check (blocked words, scam shield, photo checks): text, up to 2 photos, or a
    Wano video shared in (with optional words)."""
    if any(kind != "photo" for _, kind in photos):
        raise HTTPException(status_code=422, detail="Photos only")
    if post_id and photos:
        raise HTTPException(status_code=422, detail="A shared video is its own message")
    me = await _team_in(db, gid)
    if photos:
        return await g_.send_media(db, me, gid, photos, caption=text, client_id=client_id)
    if post_id:
        return await g_.send(db, me, gid, post_id=post_id, text=text or None, client_id=client_id)
    return await g_.send(db, me, gid, text=text, client_id=client_id)


async def edit_as_team(db, gid: str, **changes) -> dict:
    """Admin > Groups: a Wano group's description and rules, set as @WanoTeam."""
    me = await _team_in(db, gid)
    return await g_.update(db, me, gid, **{k: v for k, v in changes.items() if v is not None})


# Only Storyblocks' download server (Wano's stock-photo plan): never any other
# address, no redirects, at most one photo's size.
STOCK_HOSTS = {"d2j2uxe7jasn0r.cloudfront.net"}
# Storyblocks labels some pictures as plain files; chat_media decides if it is a photo.
OCTET = {"application/octet-stream", "binary/octet-stream"}


async def stock_photo(url: str) -> bytes:
    import httpx
    from urllib.parse import urlsplit
    from app.services import chat_media as cm
    try:
        u = urlsplit(url)
    except Exception:
        u = None
    if not u or u.scheme != "https" or u.hostname not in STOCK_HOSTS or u.port not in (None, 443) \
            or u.username or u.password:
        raise HTTPException(status_code=422, detail="Photo links must be Storyblocks downloads")
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as c:
            async with c.stream("GET", url) as r:
                ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
                if r.status_code != 200 or not (ctype.startswith("image/") or ctype in OCTET):
                    raise HTTPException(status_code=422, detail="That photo link didn't work (it may have expired)")
                chunks, size = [], 0
                async for chunk in r.aiter_bytes():
                    size += len(chunk)
                    if size > cm.PHOTO_MAX_BYTES:
                        raise HTTPException(status_code=413, detail="That photo is too big")
                    chunks.append(chunk)
                return b"".join(chunks)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="Couldn't get that photo. Try again.")
