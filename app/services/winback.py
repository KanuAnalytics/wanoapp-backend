"""Winning back people who left (Dec 2026).

Read-only today, plus one small mark:
- report(): how many accounts were last here when (2 weeks, 2 months,
  6 months, longer) and how many of them we can still reach (push, email).
  "Last here" is the newest of: the app saying it was opened (2.3.61+,
  users.last_open), their latest post and their latest comment. People who
  only watched on an app older than 2.3.61 have none of these, so they are
  counted apart as "unknown".
- mark(): when someone opens the app after 30+ days away, users.returned_at is
  set. What's new can then show a "welcome back" item only to them (the
  "returners" audience). Nothing is shown or sent by this file.
"""

from datetime import datetime, timedelta
from typing import Optional

AWAY = timedelta(days=30)          # gone this long = a returner when they open again
RETURNER_FOR = timedelta(days=14)  # how long "welcome back" items can reach them
# last here this many days ago or less -> group
BUCKETS = (("here", 14), ("away_2w_2m", 60), ("away_2m_6m", 182), ("away_6m_1y", 365))
STAFF_TYPES = ("admin", "staff", "moderator")


def _now() -> datetime:
    return datetime.utcnow()


def _naive(d):
    return d.replace(tzinfo=None) if isinstance(d, datetime) and d.tzinfo else d


async def _last_activity(db, uid) -> Optional[datetime]:
    """Their newest post or comment (both cheap: indexed by person and date)."""
    best = None
    v = await db.videos.find_one({"creator_id": uid}, {"created_at": 1}, sort=[("created_at", -1)])
    if v and isinstance(v.get("created_at"), datetime):
        best = _naive(v["created_at"])
    c = await db.comments.find_one({"user_id": uid}, {"created_at": 1}, sort=[("created_at", -1)])
    if c and isinstance(c.get("created_at"), datetime):
        cc = _naive(c["created_at"])
        best = cc if best is None or cc > best else best
    return best


async def mark(db, before: Optional[dict], now: Optional[datetime] = None) -> bool:
    """Called when the app says it was opened, with the person as they were
    before this open. True when they count as coming back."""
    if not before:
        return False
    now = now or _now()
    made = _naive(before.get("created_at"))
    if not isinstance(made, datetime) or made > now - AWAY:
        return False
    if (before.get("user_type") or "") in STAFF_TYPES or before.get("staff_role"):
        return False
    last = _naive(before.get("last_open"))
    if isinstance(last, datetime):
        away = last < now - AWAY
    else:
        # first open on an app that reports opens: only "back" if nothing else shows them here lately
        act = await _last_activity(db, before["_id"])
        away = act is None or act < now - AWAY
    if not away:
        return False
    await db.users.update_one({"_id": before["_id"]}, {"$set": {"returned_at": now}})
    return True


def is_returner(user: Optional[dict], now: Optional[datetime] = None) -> bool:
    at = _naive((user or {}).get("returned_at"))
    return isinstance(at, datetime) and at > (now or _now()) - RETURNER_FOR


async def report(db, now: Optional[datetime] = None) -> dict:
    now = now or _now()
    people = {"is_active": {"$ne": False}, "user_type": {"$nin": list(STAFF_TYPES)}}
    # newest post / comment per person
    posted = {r["_id"]: _naive(r["at"]) async for r in db.videos.aggregate([
        {"$group": {"_id": "$creator_id", "at": {"$max": "$created_at"}}}], allowDiskUse=True)}
    commented = {r["_id"]: _naive(r["at"]) async for r in db.comments.aggregate([
        {"$group": {"_id": "$user_id", "at": {"$max": "$created_at"}}}], allowDiskUse=True)}
    names = [b[0] for b in BUCKETS] + ["away_1y_plus", "unknown"]
    out = {k: {"people": 0, "push": 0, "email": 0} for k in names}
    total = returned = 0
    proj = {"last_open": 1, "expo_push_tokens": 1, "email": 1, "returned_at": 1}
    async for u in db.users.find(people, proj):
        total += 1
        seen = [d for d in (_naive(u.get("last_open")), posted.get(u["_id"]), commented.get(u["_id"]))
                if isinstance(d, datetime)]
        if not seen:
            key = "unknown"
        else:
            days = (now - max(seen)).days
            key = next((n for n, d in BUCKETS if days < d), "away_1y_plus")
        row = out[key]
        row["people"] += 1
        if u.get("expo_push_tokens"):
            row["push"] += 1
        if isinstance(u.get("email"), str) and "@" in u["email"]:
            row["email"] += 1
        if is_returner(u, now):
            returned += 1
    return {"at": now.isoformat(), "total": total, "back_last_14_days": returned, "groups": out,
            "note": "Last here = newest of: app opened (2.3.61+), a post, a comment. 'unknown' = never opened 2.3.61+ "
                    "and never posted or commented (often people who only watched on old apps)."}
