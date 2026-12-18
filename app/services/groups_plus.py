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
        await db.group_messages.update_one({"_id": r["message_id"]}, {"$set": {"hidden": True, "removed_by_wano": True}})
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
    async for m in db.group_messages.find({"sender_id": uid, "deleted": {"$ne": True}}, {"voice": 1}):
        await db.group_messages.update_one({"_id": m["_id"]}, {"$set": {"deleted": True, "deleted_by": uid},
                                                               "$unset": {"text": "", "voice": "", "poll": ""}})
        key = (m.get("voice") or {}).get("audio_key")
        if key:
            try:
                await dm._drop_audio(key)
            except Exception:
                pass
        n += 1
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
