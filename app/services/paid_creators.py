"""Paid creators: the people Wano pays to post, and whether they're delivering.

The deal (per creator, defaults below): TARGET videos a month, spread out.
Only MAX_PER_DAY posts a day count toward the target, and they must land on
at least MIN_DAYS different days, so a pile of posts on the last day doesn't
count. Only public posts that are still up, ready to play and not held by
moderation count, so a post deleted later drops off the count again.
Days are the creator's local days (country time zone, as elsewhere).

Admin > Paid creators shows the board (any month). With the "paid_creators"
switch on, the creators and the admins also get pushes:

- creator: progress at 5/10/15 videos, done, applause past the target (the
  first extra video, then every 5), a heads-up when today's posts go past
  what counts, and a nudge after QUIET_DAYS without a post (at most one every
  QUIET_DAYS). At most one of these a day, none in quiet hours.
- admins: a Monday-morning summary (Kampala time) of who's on track.

The board itself works with the switch off; only the messages wait for it.
"""

import calendar
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from bson import ObjectId

from app.services.growth_notifications import (
    BODY_MAX, TITLE_MAX, _clip, _local, _naive, _offset, _quiet, _send_one, _tokens, _utcnow,
    counted_posts, month_start,
)

logger = logging.getLogger(__name__)

SWITCH = "paid_creators"
TARGET = 20
MAX_PER_DAY = 2
MIN_DAYS = 15
MILESTONES = (5, 10, 15)
APPLAUSE_EVERY = 5
QUIET_DAYS = 3
BEHIND_SLACK = 2            # videos behind an even pace before "behind"
NUDGE_HOURS = (9, 13)       # creator's local time for the "you've gone quiet" nudge
ADMIN_SUMMARY_HOURS = (9, 12)   # Monday, Kampala time
KAMPALA = timedelta(hours=3)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]

STATUS_TEXT = {
    "exceeded": "Above target",
    "done": "Done",
    "spread": "Needs more days",
    "quiet": "Gone quiet",
    "behind": "Falling behind",
    "on_track": "On track",
    "ended_short": "Missed",
}


def _counts(row: dict) -> dict:
    def pick(key, default, lo, hi):
        v = row.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else default
    return {"target": pick("target", TARGET, 1, 500), "max_per_day": pick("max_per_day", MAX_PER_DAY, 1, 50),
            "min_days": pick("min_days", MIN_DAYS, 0, 31)}


def _post_filter() -> dict:
    """Public, live, playable, not held: what keeps the app alive."""
    return {**counted_posts(), "privacy": "public", "moderation.state": {"$nin": ["held", "removed"]},
            "brought_in": {"$exists": False}}   # videos made for another app aren't new Wano posts


def month_bounds(local_any: datetime) -> (datetime, datetime):
    start = month_start(local_any)
    return start, month_start(local_any, -1)


async def progress(db, row: dict, user: dict, now: Optional[datetime] = None,
                   month: Optional[datetime] = None) -> dict:
    """Where one creator stands for a month (this month by default)."""
    now = now or _utcnow()
    local_now = _naive(_local(user, now))        # wall-clock time where the creator lives
    start_local, end_local = month_bounds(month or local_now)
    off = _offset(user)
    finished = local_now >= end_local
    if local_now < start_local:
        local_now = start_local
    c = _counts(row)
    per_day: Dict[str, int] = {}
    last_local = None
    cursor = db.videos.find({**_post_filter(), "creator_id": user["_id"],
                             "created_at": {"$gte": _naive(start_local - off), "$lt": _naive(end_local - off)}},
                            {"created_at": 1})
    async for v in cursor:
        at = v.get("created_at")
        if not isinstance(at, datetime):
            continue
        loc = _naive(at) + off
        key = loc.date().isoformat()
        per_day[key] = per_day.get(key, 0) + 1
        if last_local is None or loc > last_local:
            last_local = loc
    # The last post overall (it may be in an earlier month) decides "gone quiet".
    if last_local is None and not finished:
        prev = await db.videos.find_one({**_post_filter(), "creator_id": user["_id"],
                                         "created_at": {"$lt": _naive(end_local - off)}},
                                        {"created_at": 1}, sort=[("created_at", -1)])
        if prev and isinstance(prev.get("created_at"), datetime):
            last_local = _naive(prev["created_at"]) + off
    queued = 0 if finished else await db.videos.count_documents(
        {"creator_id": user["_id"], "status": {"$in": ["scheduled", "publishing"]}, "spread": True})
    raw = sum(per_day.values())
    counted = sum(min(n, c["max_per_day"]) for n in per_day.values())
    days = len(per_day)
    bunched = sorted(d for d, n in per_day.items() if n > c["max_per_day"])
    days_in_month = calendar.monthrange(start_local.year, start_local.month)[1]
    today = days_in_month if finished else local_now.day
    days_left = 0 if finished else days_in_month - today + 1           # today still counts
    expected = c["target"] * today / days_in_month
    since_last = None if last_local is None else (local_now.date() - last_local.date()).days
    hit = counted >= c["target"]
    if hit and days >= c["min_days"]:
        status = "exceeded" if counted > c["target"] else "done"
    elif hit:
        status = "spread"
    elif finished:
        status = "ended_short"
    elif since_last is None and today > QUIET_DAYS or since_last is not None and since_last >= QUIET_DAYS:
        status = "quiet"
    elif counted < expected - BEHIND_SLACK:
        status = "behind"
    else:
        status = "on_track"
    still_needed = max(c["target"] - counted, 0)
    return {
        "user_id": str(user["_id"]), "username": user.get("username"), "display_name": user.get("display_name"),
        "month": f"{start_local:%Y-%m}", "month_name": MONTHS[start_local.month - 1], **c,
        "posted": raw, "counted": counted, "days_posted": days, "bunched_days": bunched,
        "per_day": dict(sorted(per_day.items())), "last_post": last_local.isoformat() if last_local else None,
        "days_since_last": since_last, "days_left": days_left, "days_in_month": days_in_month,
        "expected_by_now": round(expected, 1), "still_needed": still_needed,
        "max_possible": counted + days_left * c["max_per_day"] if not finished else counted,
        "status": status, "status_text": STATUS_TEXT[status], "finished": finished,
        "today_posts": 0 if finished else per_day.get(local_now.date().isoformat(), 0),
        "note": row.get("note") or "", "queued": queued,
    }


async def roster(db) -> List[dict]:
    return await db.paid_creators.find({"active": True}).sort("added_at", 1).to_list(length=500)


async def board(db, month: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """Admin > Paid creators: everyone on the roster, for this or an earlier month."""
    now = now or _utcnow()
    when = None
    if month:
        try:
            when = datetime.strptime(month, "%Y-%m")
        except ValueError:
            when = None
    rows = await roster(db)
    users = {u["_id"]: u for u in await db.users.find(
        {"_id": {"$in": [r["_id"] for r in rows]}},
        {"username": 1, "display_name": 1, "localization": 1, "expo_push_tokens": 1}).to_list(length=len(rows) or 1)}
    out = []
    for r in rows:
        u = users.get(r["_id"])
        if not u:
            continue
        p = await progress(db, r, u, now, when)
        p["can_notify"] = bool(_tokens(u))
        out.append(p)
    order = {"quiet": 0, "behind": 1, "ended_short": 1, "spread": 2, "on_track": 3, "done": 4, "exceeded": 5}
    out.sort(key=lambda p: (order.get(p["status"], 9), p["counted"]))
    from app.services.creator_push import on
    return {"month": out[0]["month"] if out else f"{(when or _naive(_local({}, now))):%Y-%m}",
            "switch_on": await on(db, SWITCH), "creators": out,
            "defaults": {"target": TARGET, "max_per_day": MAX_PER_DAY, "min_days": MIN_DAYS}}


# ---------------------------------------------------------------- messages

async def _once(db, user_id, key: str, now: datetime) -> bool:
    try:
        await db.paid_creator_sends.insert_one({"_id": f"{user_id}:{key}", "user_id": user_id, "key": key,
                                                "at": _naive(now)})
        return True
    except Exception:
        return False


async def _sent(db, user_id, key: str) -> bool:
    return bool(await db.paid_creator_sends.find_one({"_id": f"{user_id}:{key}"}, {"_id": 1}))


def _v(n: int) -> str:
    return f"{n} video" if n == 1 else f"{n} videos"


def message_for(p: dict, sent: set, local: datetime) -> Optional[tuple]:
    """(key, title, body) for the one message this creator should get now, or None.
    `sent` holds the keys already sent this month. Pure, so it can be tested."""
    m, name, target, counted = p["month"], p["month_name"], p["target"], p["counted"]
    left = p["days_left"]
    if p["finished"]:
        return None
    # Above the target: the first extra video, then every APPLAUSE_EVERY.
    if counted > target and p["days_posted"] >= p["min_days"]:
        extra = counted - target
        step = 1 if extra < APPLAUSE_EVERY else extra - extra % APPLAUSE_EVERY
        key = f"applause:{m}:{step}"
        if key not in sent:
            body = (f"{_v(counted)} in {name}, {extra} more than your {target}. "
                    "You're carrying Wano right now, thank you 🙌")
            return key, "Above and beyond 👏👏", body
    if counted >= target and p["days_posted"] >= p["min_days"]:
        key = f"done:{m}"
        if key not in sent:
            return key, f"You hit your {target} for {name} 🎉", \
                f"{_v(counted)} over {p['days_posted']} days. Thank you for keeping Wano alive. Anything more is a bonus 👏"
    if counted >= target and p["days_posted"] < p["min_days"]:
        if f"spread:{m}" not in sent:
            more = p["min_days"] - p["days_posted"]
            return f"spread:{m}", "Nearly there: spread them out 📅", \
                (f"You've posted {_v(counted)}, but on {p['days_posted']} days. Post on {more} more "
                 f"{'day' if more == 1 else 'days'} this month to complete your {name}.")
    # Today's posts went past what counts.
    if p["today_posts"] > p["max_per_day"]:
        key = f"bunch:{local.date().isoformat()}"
        if key not in sent:
            return key, "Save some for tomorrow 📅", \
                (f"Only {p['max_per_day']} videos a day count toward your {target}. "
                 "Keep the rest for the coming days, so Wano stays fresh every day.")
    # Progress milestones: only the highest one reached and not yet sent.
    for ms in sorted((x for x in MILESTONES if x < target and counted < target), reverse=True):
        if counted >= ms:
            key = f"progress:{m}:{ms}"
            if key not in sent:
                return key, "Nice one 🎬", \
                    (f"That's {counted} of your {target} videos for {name}: "
                     f"{max(target - counted, 0)} to go, {left} {'day' if left == 1 else 'days'} left.")
            break
    # Gone quiet: a nudge in the morning, at most every QUIET_DAYS.
    since = p["days_since_last"]
    quiet = (since is not None and since >= QUIET_DAYS) or (since is None and local.day > QUIET_DAYS)
    if quiet and counted < target and NUDGE_HOURS[0] <= local.hour < NUDGE_HOURS[1]:
        bucket = (local.date().toordinal()) // QUIET_DAYS
        key = f"quiet:{m}:{bucket}"
        if key not in sent:
            need = max(target - counted, 0)
            when = f"{since} days" if since is not None else "a while"
            return key, "We miss your videos 🎬", \
                (f"It's been {when} since your last post. {_v(need)} to go for {name}, "
                 f"{left} {'day' if left == 1 else 'days'} left. One today keeps you on track.")
    return None


async def creator_messages(db, now: Optional[datetime] = None) -> dict:
    """Every 30 minutes with the switch on: at most one message per creator a day."""
    from app.services.creator_push import on
    out = {"sent": 0, "skipped": 0}
    if not await on(db, SWITCH):
        return out
    now = now or _utcnow()
    for row in await roster(db):
        user = await db.users.find_one({"_id": row["_id"], "is_active": {"$ne": False}},
                                       {"username": 1, "display_name": 1, "localization": 1, "expo_push_tokens": 1})
        if not user or not _tokens(user) or _quiet(user, now):
            out["skipped"] += 1
            continue
        local = _local(user, now)
        p = await progress(db, row, user, now)
        sent = {d["key"] async for d in db.paid_creator_sends.find(
            {"user_id": user["_id"], "key": {"$regex": f":{p['month']}(:|$)|^bunch:"}}, {"key": 1})}
        msg = message_for(p, sent, local)
        if not msg:
            continue
        key, title, body = msg
        day = f"day:{local.date().isoformat()}"
        if await _sent(db, user["_id"], day):
            continue        # one a day
        if not await _once(db, user["_id"], key, now):
            continue        # another run got there first
        await _once(db, user["_id"], day, now)
        if key.startswith("progress:"):     # lower milestones are behind them now
            for ms in MILESTONES:
                if ms < int(key.rsplit(":", 1)[1]):
                    await _once(db, user["_id"], f"progress:{p['month']}:{ms}", now)
        if key.startswith("applause:"):
            step = int(key.rsplit(":", 1)[1])
            await _once(db, user["_id"], f"done:{p['month']}", now)
            for s in range(1, step):
                await _once(db, user["_id"], f"applause:{p['month']}:{s}", now)
        for t in _tokens(user):
            await _send_one(t, _clip(body, BODY_MAX), {"type": "paid_creator", "screen": "creator_stats"},
                            _clip(title, TITLE_MAX))
        out["sent"] += 1
    return out


def summary_text(board_rows: List[dict]) -> str:
    if not board_rows:
        return "Nobody on the list yet."
    counts: Dict[str, int] = {}
    for p in board_rows:
        counts[p["status_text"]] = counts.get(p["status_text"], 0) + 1
    head = ", ".join(f"{n} {k.lower()}" for k, n in counts.items())
    people = "; ".join(f"{p['display_name'] or p['username']} {p['counted']}/{p['target']}" for p in board_rows)
    return f"{head}. {people}"


async def admin_summary(db, now: Optional[datetime] = None) -> dict:
    """Monday morning, Kampala time: who's on track, to every admin with the app."""
    from app.services.creator_push import on
    now = now or _utcnow()
    kla = now + KAMPALA
    if not await on(db, SWITCH) or kla.weekday() != 0 or not (ADMIN_SUMMARY_HOURS[0] <= kla.hour < ADMIN_SUMMARY_HOURS[1]):
        return {"sent": 0}
    b = await board(db, now=now)
    if not b["creators"]:
        return {"sent": 0}
    week = f"{kla:%G-W%V}"
    sent = 0
    async for admin in db.users.find({"user_type": "admin", "is_active": {"$ne": False},
                                      "expo_push_tokens.0": {"$exists": True}}, {"expo_push_tokens": 1}):
        if not await _once(db, admin["_id"], f"admin_summary:{week}", now):
            continue
        for t in _tokens(admin):
            await _send_one(t, _clip(summary_text(b["creators"]), 178),
                            {"type": "admin_paid_creators"}, f"Paid creators, {b['creators'][0]['month_name']}")
        sent += 1
    return {"sent": sent}


async def run(db) -> dict:
    return {"creators": await creator_messages(db), "admins": await admin_summary(db)}


# ---------------------------------------------------------------- spreading a dump
#
# "paid_spread" switch (off until Eilmer turns it on): when a creator on the
# list posts more than max_per_day public posts in a (local) day, the extra
# ones are saved as scheduled posts on the next days with room, max_per_day
# a day, instead of going live at once. The scheduled-posts machinery does
# the rest: hidden until due, then live with that day as its date (so it
# counts on the day it goes out). Replies, trial posts, private/unlisted
# posts and posts the creator scheduled themselves are left alone.

SPREAD_SWITCH = "paid_spread"
SPREAD_HORIZON_DAYS = 90
FIRST_SLOT_HOUR = 10        # local time; slots spread from here to LAST_SLOT_HOUR
LAST_SLOT_HOUR = 19


def _occupying() -> dict:
    """Public posts that are (or are about to be) live: counted for "today"
    whether or not Cloudflare has finished processing them yet."""
    return {"is_active": True, "privacy": "public", "status": {"$nin": ["scheduled", "publishing", "cancelled"]},
            "moderation.state": {"$nin": ["removed"]}}


def slot_hour(k: int, per_day: int) -> float:
    """Local hour of the k-th slot (0-based) when per_day posts go out a day."""
    if per_day <= 1:
        return FIRST_SLOT_HOUR
    return FIRST_SLOT_HOUR + (LAST_SLOT_HOUR - FIRST_SLOT_HOUR) * min(k, per_day - 1) / (per_day - 1)


async def spread_slot(db, user_id, now: Optional[datetime] = None) -> Optional[datetime]:
    """Naive UTC time this new post should go out, or None to post it now."""
    from app.services.creator_push import on
    try:
        if not await on(db, SPREAD_SWITCH):
            return None
        uid = ObjectId(str(user_id))
        row = await db.paid_creators.find_one({"_id": uid, "active": True})
        if not row:
            return None
        user = await db.users.find_one({"_id": uid}, {"localization": 1}) or {"_id": uid}
        per_day = _counts(row)["max_per_day"]
        now = _naive(now or _utcnow())
        off = _offset(user)
        today = datetime((now + off).year, (now + off).month, (now + off).day)
        live = await db.videos.count_documents({**_occupying(), "creator_id": uid,
                                                "created_at": {"$gte": today - off, "$lt": today + timedelta(days=1) - off}})
        horizon = today + timedelta(days=SPREAD_HORIZON_DAYS + 1)
        taken: Dict[str, int] = {}
        async for v in db.videos.find({"creator_id": uid, "status": {"$in": ["scheduled", "publishing"]},
                                       "scheduled_at": {"$gte": today - off, "$lt": horizon - off}},
                                      {"scheduled_at": 1}):
            if isinstance(v.get("scheduled_at"), datetime):
                d = (_naive(v["scheduled_at"]) + off).date().isoformat()
                taken[d] = taken.get(d, 0) + 1
        if live + taken.get(today.date().isoformat(), 0) < per_day:
            return None
        for i in range(1, SPREAD_HORIZON_DAYS + 1):
            day = today + timedelta(days=i)
            used = taken.get(day.date().isoformat(), 0)
            if used < per_day:
                local = day + timedelta(hours=slot_hour(used, per_day))
                return local - off
        return None         # 90 days full: let it post now rather than lose it
    except Exception:
        logger.exception("Could not decide whether to spread a post; posting it now")
        return None


def _when(local: datetime, today: datetime) -> str:
    days = (local.date() - today.date()).days
    day = "tomorrow" if days == 1 else local.strftime("%A") if days < 7 else local.strftime("%-d %B")
    return f"{day} at {local:%H:%M}"


async def after_post(db, user_id, spread_at: Optional[datetime] = None, now: Optional[datetime] = None) -> None:
    """Right after a paid creator posts: tell them at once (not 30 minutes later)
    when today's posts go past what counts, or that the extras were queued."""
    from app.services.creator_push import on
    try:
        uid = ObjectId(str(user_id))
        row = await db.paid_creators.find_one({"_id": uid, "active": True})
        if not row:
            return
        spread_on, reminders_on = await on(db, SPREAD_SWITCH), await on(db, SWITCH)
        if not (spread_on or reminders_on):
            return
        user = await db.users.find_one({"_id": uid}, {"localization": 1, "expo_push_tokens": 1})
        if not user or not _tokens(user):
            return
        now = now or _utcnow()
        local = _naive(_local(user, now))
        today = datetime(local.year, local.month, local.day)
        c = _counts(row)
        date = today.date().isoformat()
        if spread_at is not None and spread_on:
            if not await _once(db, uid, f"spreadnote:{date}", now):
                return      # once a day, however many they post
            title = f"More than {c['max_per_day']} today? We've got you 📅"
            body = (f"{c['max_per_day']} of today's videos are live. The rest will go out {c['max_per_day']} a day, "
                    f"starting {_when(_naive(spread_at) + _offset(user), today)}, so your followers see you every day. "
                    "They're under Scheduled posts.")
        elif reminders_on:
            off = _offset(user)
            n = await db.videos.count_documents({**_occupying(), "creator_id": uid,
                                                 "created_at": {"$gte": today - off, "$lt": today + timedelta(days=1) - off}})
            if n <= c["max_per_day"] or not await _once(db, uid, f"bunch:{date}", now):
                return
            title = "Save some for tomorrow 📅"
            body = (f"Only {c['max_per_day']} videos a day count toward your {c['target']}. "
                    "Keep the rest for the coming days, so Wano stays fresh every day.")
        else:
            return
        await _once(db, uid, f"day:{date}", now)       # the reminders loop sends nothing else today
        for t in _tokens(user):
            await _send_one(t, _clip(body, BODY_MAX), {"type": "paid_creator", "screen": "profile_v2"},
                            _clip(title, TITLE_MAX))
    except Exception:
        logger.exception("Paid creator heads-up failed")
