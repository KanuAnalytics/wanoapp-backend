"""Celebrations ("celebrations" switch, app 2.3.85).

One entry per celebration of Africa and the diaspora (app/data/celebrations_2027.json,
210 for 2027, filled in from the team's Sheet). Admin imports the list, edits each entry
and marks it ready; nothing shows in the app until the switch is on AND the entry is
ready and not paused.

What the app gets:
- Coming up: the next celebrations for this person (their country first, then those for
  everyone, then the rest), each with a countdown in the person's own time zone.
- The picture builds up before the day: BUILD_MIN of 7 pieces a week out, one more each
  day, complete on the day. A moon or "confirm nearer" date only completes (and only
  moves) once Admin has confirmed the date; until then the app says "expected".
- Lights: posts with the celebration's hashtag, by country. A city is named only once
  CITY_MIN adults (known birthday, 18+) have posted from it; under-18s and unknown ages
  never count toward a city. Only public, live posts that moderation hasn't held or
  removed count. Worked out at most every LIGHTS_TTL seconds per celebration.
- Posts: the celebration's hashtag feed. An adult-shelf celebration (built around
  children, like Ashenda and Buhe) shows known adults' posts only.
- Stamps: one per celebration per account. A greeting or the quiz gives the stamp
  without points. A post with the hashtag that is still up after a day gives the stamp
  and STAMP_POINTS once, from a phone-verified account, as a points *grant*: grants buy
  boosts and are never counted in the creators' cash pool (points.py).
- Reminders: the morning before and the morning of, in the person's own time zone.

Switch off: every user endpoint answers 404; the art files are still served (they're
just pictures) so Admin can preview them.
"""

import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger(__name__)

SWITCH = "celebrations"
DATA = Path(__file__).resolve().parent.parent / "data" / "celebrations_2027.json"
ART_DIR = Path(__file__).resolve().parent.parent / "static" / "celebrations"
ART_NAME = re.compile(r"^[a-z0-9-]{1,70}\.(svg|webp)$")
ART_TYPES = {"svg": "image/svg+xml", "webp": "image/webp"}

BUILD_PIECES = 7
BUILD_MIN = 3                 # pieces shown from a week out, so it never looks broken
SOON_DAYS = 45                # Coming up looks this far ahead
ALL_DAYS = 400                # "See all"
CITY_MIN = 5                  # adults from one city before the city is named
LIGHTS_TTL = 300
LIGHTS_BEFORE = timedelta(days=14)
STAMP_POINTS = 10
STAMP_AFTER = timedelta(hours=24)
STAMP_WINDOW_BEFORE = timedelta(days=7)
STAMP_WINDOW_AFTER = timedelta(days=3)
REMIND_HOURS = (8, 10)        # local morning window for reminders
KINDS = ("national", "culture", "faith", "diaspora", "season")
DATE_IS = ("fixed", "moon", "confirm")
TAG = re.compile(r"^[A-Za-z0-9_]{2,30}$")
LANG = re.compile(r"^[a-z]{2,3}$")
ISO2 = re.compile(r"^[A-Z]{2}$")

_lights_cache: Dict[str, tuple] = {}


class CelebrationError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _utcnow() -> datetime:
    return datetime.utcnow()


async def on(db) -> bool:
    from app.services import creator_push
    return await creator_push.on(db, SWITCH)


def seed_rows() -> List[dict]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def art_path(name: str) -> Optional[Path]:
    """The art file for a name like '01-19-timkat.svg', or None."""
    if not isinstance(name, str) or not ART_NAME.match(name):
        return None
    p = ART_DIR / name
    try:
        if p.resolve().parent != ART_DIR.resolve():
            return None
    except OSError:
        return None
    return p if p.is_file() else None


_photo_cache: dict = {}


def photo_url(slug) -> Optional[str]:
    """The painted picture (a WebP next to the SVG, named after the slug), or None.
    The app shows it only when the painted_art switch is on; otherwise it keeps the SVG."""
    if not isinstance(slug, str):
        return None
    if slug not in _photo_cache:
        _photo_cache[slug] = bool(art_path(f"{slug}.webp"))
    return f"/api/v1/celebrations/art/{slug}.webp" if _photo_cache[slug] else None


# ------------------------------------------------------------------ dates

def local_today(tz_minutes: int, now: Optional[datetime] = None) -> date:
    tz = max(-720, min(840, int(tz_minutes or 0)))
    return ((now or _utcnow()) + timedelta(minutes=tz)).date()


def _start(c: dict) -> date:
    return date.fromisoformat(c["date"])


def _end(c: dict) -> date:
    return _start(c) + timedelta(days=max(1, int(c.get("days") or 1)) - 1)


def settled(c: dict) -> bool:
    """A fixed date, or a moon / confirm-nearer date that Admin has confirmed."""
    return c.get("date_is", "fixed") == "fixed" or c.get("confirmed") is True


def state_of(c: dict, today: date) -> dict:
    start, end = _start(c), _end(c)
    days_left = (start - today).days
    if today > end:
        phase = "over"
    elif today >= start:
        phase = "on"
    else:
        phase = "coming"
    if phase == "coming":
        pieces = max(BUILD_MIN, min(BUILD_PIECES - 1, BUILD_PIECES - days_left))
    else:
        pieces = BUILD_PIECES
    ok = settled(c)
    if not ok:
        pieces = min(pieces, BUILD_PIECES - 1)        # never complete on a guessed date
    out = {"phase": phase, "days_left": max(0, days_left), "pieces": pieces, "of": BUILD_PIECES,
           "alive": phase == "on" and ok, "expected": not ok}
    if phase == "on" and end > start:
        out["day_of"] = [(today - start).days + 1, (end - start).days + 1]
    return out


# ------------------------------------------------------------------ what the app sees

def _visible_filter() -> dict:
    """Every celebration comes on by itself as its date gets near (Coming up: 45 days
    ahead; See all: the whole year ahead). The team can only pause one."""
    return {"paused": {"$ne": True}}


def public(c: dict, today: date, lang: Optional[str] = None) -> dict:
    greetings = c.get("greetings") if isinstance(c.get("greetings"), dict) else {}
    lang = lang if isinstance(lang, str) and LANG.match(lang or "") else "en"
    default = c.get("greeting_default") if isinstance(c.get("greeting_default"), str) else None
    greeting = greetings.get(lang) or greetings.get("en") or default or c["title"]
    return {
        "slug": c["_id"], "title": c["title"], "date": c["date"], "days": int(c.get("days") or 1),
        "kind": c.get("kind"), "countries": c.get("countries") or [], "flag": c.get("flag"),
        "hashtag": c.get("hashtag"), "art": f"/api/v1/celebrations/art/{c['art']}" if c.get("art") else None,
        "art_photo": photo_url(c["_id"]),
        "art_alt": c.get("note"), "greeting": greeting, "greeting_lang": lang if greetings.get(lang) else "en",
        "greetings": {**({"en": default} if default else {}), **{k: v for k, v in greetings.items() if isinstance(v, str)}},
        "challenge_id": str(c["challenge_id"]) if c.get("challenge_id") else None,
        "faith": bool(c.get("faith")), "adult_shelf": bool(c.get("adult_shelf")),
        **state_of(c, today),
    }


def _rank(c: dict, country: Optional[str]) -> int:
    cs = [x.upper() for x in c.get("countries") or []]
    """Coming up: the person's own country first; after that simply what's soonest,
    whether it's for everyone or for another country (today before next month)."""
    return 0 if country and country.upper() in cs else 1


async def upcoming(db, user_id: str, tz: int = 0, lang: Optional[str] = None, limit: int = 3,
                   all_of_them: bool = False, now: Optional[datetime] = None) -> List[dict]:
    from app.services import home_ground
    today = local_today(tz, now)
    ahead = ALL_DAYS if all_of_them else SOON_DAYS
    user = await db.users.find_one({"_id": ObjectId(user_id)}, {"localization": 1}) if ObjectId.is_valid(str(user_id)) else None
    country = home_ground.country_of(user or {})
    rows = []
    async for c in db.celebrations.find(_visible_filter()):
        try:
            st = state_of(c, today)
        except (KeyError, ValueError):
            continue
        if st["phase"] == "over" or st["days_left"] > ahead:
            continue
        if st["phase"] == "on":
            day = 0 if _start(c) == today else ONGOING      # a festival that started earlier waits its turn
        else:
            day = st["days_left"]
        rows.append((day, _rank(c, country), c))
    if all_of_them:
        rows.sort(key=lambda r: (r[0], r[1], r[2]["title"]))
        return [public(c, today, lang) for _, _, c in rows[:max(1, min(int(limit), 250))]]
    return [public(c, today, lang) for c in next_day(rows, limit)]


ONGOING = 10_000          # in Coming up, a festival that started earlier ranks after every new day
OWN_FIRST_DAYS = 7        # your own country's day takes the row when it's this close
ROW_MAX = 3


def next_day(rows: List[tuple], limit: int = ROW_MAX) -> List[dict]:
    """Coming up shows one day, not a crowd: the next day that has celebrations (today
    first), or your own country's day when it is within a week. Only what falls on that
    day, your country's first, at most 3. See all has the rest."""
    if not rows:
        return []
    own = [r for r in rows if r[1] == 0 and r[0] <= OWN_FIRST_DAYS]
    target = min(r[0] for r in own) if own else min(r[0] for r in rows)
    same = sorted((r for r in rows if r[0] == target), key=lambda r: (r[1], r[2]["title"]))
    return [c for _, _, c in same[:max(1, min(int(limit), ROW_MAX))]]


async def get(db, slug: str) -> dict:
    if not isinstance(slug, str) or len(slug) > 70:
        raise CelebrationError("missing", "Not found", 404)
    c = await db.celebrations.find_one({"_id": slug, **_visible_filter()})
    if not c:
        raise CelebrationError("missing", "Not found", 404)
    return c


async def page(db, user_id: str, slug: str, tz: int = 0, lang: Optional[str] = None,
               now: Optional[datetime] = None) -> dict:
    c = await get(db, slug)
    today = local_today(tz, now)
    out = public(c, today, lang)
    out["lights"] = await lights(db, c, now)
    st = await db.celebration_stamps.find_one({"_id": f"{user_id}:{slug}"}, {"_id": 1})
    rem = await db.celebration_reminders.find_one({"_id": f"{user_id}:{slug}"}, {"on": 1})
    out["stamped"] = bool(st)
    out["reminding"] = bool(rem and rem.get("on"))
    return out


# ------------------------------------------------------------------ lights

def _tag_match(tag: str) -> dict:
    return {"$regex": f"^#?{re.escape(tag)}$", "$options": "i"}


def _post_filter(c: dict, now: datetime) -> dict:
    start = datetime.combine(_start(c), datetime.min.time())
    end = datetime.combine(_end(c), datetime.min.time()) + timedelta(days=2)
    return {"hashtags": _tag_match(c.get("hashtag") or "-"), "is_active": True, "privacy": "public",
            "moderation.state": {"$nin": ["held", "removed"]},
            "created_at": {"$gte": start - LIGHTS_BEFORE, "$lte": min(end, now)}}


async def lights(db, c: dict, now: Optional[datetime] = None) -> dict:
    """{total, countries: [{country, posts}], cities: [{city, country, posts}]}."""
    from app.services import home_ground
    now = now or _utcnow()
    hit = _lights_cache.get(c["_id"])
    if hit and hit[0] > time.monotonic():
        return hit[1]
    per_creator: Dict[ObjectId, int] = {}
    async for row in db.videos.aggregate([
        {"$match": _post_filter(c, now)},
        {"$group": {"_id": "$creator_id", "n": {"$sum": 1}}},
        {"$limit": 50000},
    ]):
        if isinstance(row.get("_id"), ObjectId):
            per_creator[row["_id"]] = int(row["n"])
    countries: Dict[str, int] = {}
    total = 0
    city_posts: Dict[tuple, int] = {}
    city_adults: Dict[tuple, int] = {}
    ids = list(per_creator)
    for i in range(0, len(ids), 1000):
        async for u in db.users.find({"_id": {"$in": ids[i:i + 1000]}, "is_active": {"$ne": False}},
                                     {"localization": 1, "home_ground": 1, "date_of_birth": 1}):
            n = per_creator.get(u["_id"], 0)
            total += n
            cc = home_ground.country_of(u)
            if cc:
                countries[cc.upper()] = countries.get(cc.upper(), 0) + n
            years = home_ground.age_of(u.get("date_of_birth"), now)
            city = home_ground.city_of(u)
            if city and cc and years is not None and years >= 18:
                key = (city, cc.upper())
                city_posts[key] = city_posts.get(key, 0) + n
                city_adults[key] = city_adults.get(key, 0) + 1
    out = {
        "total": total,
        "countries": [{"country": k, "posts": v} for k, v in sorted(countries.items(), key=lambda kv: -kv[1])][:60],
        "cities": [{"city": home_ground.CITY.get(k[0], {}).get("name", k[0]), "country": k[1], "posts": v}
                   for k, v in sorted(city_posts.items(), key=lambda kv: -kv[1]) if city_adults[k] >= CITY_MIN][:30],
    }
    _lights_cache[c["_id"]] = (time.monotonic() + LIGHTS_TTL, out)
    return out


def clear_cache():
    _lights_cache.clear()


# ------------------------------------------------------------------ posts shelf

async def posts(db, slug: str, skip: int = 0, limit: int = 20, now: Optional[datetime] = None,
                viewer_id: Optional[str] = None) -> List[dict]:
    """The hashtag's posts, newest first, in the same shape as search results. Never
    posts by someone the viewer blocked or who blocked the viewer."""
    from app.services import staff
    from app.services.creators import _showable
    c = await get(db, slug)
    now = now or _utcnow()
    vid = ObjectId(viewer_id) if viewer_id and ObjectId.is_valid(str(viewer_id)) else None
    hidden = set()
    if vid:
        v = await db.users.find_one({"_id": vid}, {"blocked_users": 1, "blocked_by": 1}) or {}
        hidden = {x for x in list(v.get("blocked_users") or []) + list(v.get("blocked_by") or []) if isinstance(x, ObjectId)}
    q = {**_post_filter(c, now), **{k: v for k, v in _showable().items() if k not in ("is_active", "privacy")}}
    out, want, seen = [], max(1, min(int(limit), 50)), 0
    cursor = db.videos.find(q, {"description": 1, "created_at": 1, "urls": 1, "creator_id": 1}).sort("created_at", -1)
    users: Dict[ObjectId, dict] = {}
    async for d in cursor:
        cid = d.get("creator_id")
        if cid not in users:
            users[cid] = await db.users.find_one({"_id": cid}, {"username": 1, "display_name": 1, "profile_picture": 1,
                                                              "date_of_birth": 1, "is_active": 1, "blocked_users": 1}) or {}
        u = users[cid]
        if u.get("is_active") is False or cid in hidden or (vid and vid in (u.get("blocked_users") or [])):
            continue
        if c.get("adult_shelf") and not staff.is_adult(u):
            continue
        seen += 1
        if seen <= skip:
            continue
        at = d.get("created_at")
        out.append({"_id": str(d["_id"]), "creator_id": str(cid) if cid else None,
                    "description": d.get("description"),
                    "created_at": at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z" if isinstance(at, datetime) else None,
                    "thumbnail": (d.get("urls") or {}).get("thumbnail") if isinstance(d.get("urls"), dict) else None,
                    "user": {k: u[k] for k in ("username", "display_name", "profile_picture") if k in u}})
        if len(out) >= want:
            break
    return out


# ------------------------------------------------------------------ stamps

def _in_stamp_window(c: dict, now: datetime) -> bool:
    start = datetime.combine(_start(c), datetime.min.time())
    end = datetime.combine(_end(c), datetime.min.time()) + timedelta(days=1)
    return start - STAMP_WINDOW_BEFORE <= now <= end + STAMP_WINDOW_AFTER


async def stamp(db, user_id: str, slug: str, via: str, now: Optional[datetime] = None) -> dict:
    """A greeting or the quiz: the stamp, never points."""
    if via not in ("greeting", "quiz"):
        raise CelebrationError("bad", "Unknown way to stamp")
    c = await get(db, slug)
    now = now or _utcnow()
    if not _in_stamp_window(c, now):
        raise CelebrationError("closed", "This celebration's stamp isn't open now", 409)
    try:
        await db.celebration_stamps.insert_one({"_id": f"{user_id}:{slug}", "user_id": ObjectId(user_id),
                                                "slug": slug, "via": via, "points": 0, "at": now})
        new = True
    except DuplicateKeyError:
        new = False
    return {"stamped": True, "new": new}


async def award_post_stamps(db, now: Optional[datetime] = None) -> int:
    """Posts with a celebration's hashtag still up a day later: the stamp and its points, once."""
    from app.services import points
    if not await on(db):
        return 0
    now = now or _utcnow()
    given = 0
    async for c in db.celebrations.find(_visible_filter()):
        try:
            if not _in_stamp_window(c, now):
                continue
        except (KeyError, ValueError):
            continue
        q = _post_filter(c, now)
        q["created_at"]["$lte"] = now - STAMP_AFTER
        creators = await db.videos.distinct("creator_id", q)
        for cid in creators[:20000]:
            if not isinstance(cid, ObjectId):
                continue
            u = await db.users.find_one({"_id": cid, "is_active": {"$ne": False}}, {"phone_number": 1})
            if not u:
                continue
            sid = f"{cid}:{c['_id']}"
            try:
                await db.celebration_stamps.insert_one({"_id": sid, "user_id": cid, "slug": c["_id"], "via": "post",
                                                        "points": 0, "at": now})
            except DuplicateKeyError:
                pass
            if not (isinstance(u.get("phone_number"), str) and u["phone_number"].strip()):
                continue                                  # the stamp, but points need a phone
            r = await db.celebration_stamps.update_one({"_id": sid, "points": {"$in": [0, None]}},
                                                       {"$set": {"points": STAMP_POINTS, "points_at": now, "via": "post"}})
            if r.modified_count == 1:
                await points.grant(db, cid, STAMP_POINTS, f"celebration {c['_id']}")
                given += 1
    return given


async def passport(db, user_id: str) -> dict:
    total = await db.celebrations.count_documents(_visible_filter())
    rows = []
    async for s in db.celebration_stamps.find({"user_id": ObjectId(user_id)}).sort("at", -1).limit(500):
        c = await db.celebrations.find_one({"_id": s["slug"]}, {"title": 1, "art": 1, "date": 1})
        if c:
            rows.append({"slug": s["slug"], "title": c["title"], "date": c.get("date"),
                         "art": f"/api/v1/celebrations/art/{c['art']}" if c.get("art") else None,
                         "art_photo": photo_url(s["slug"]),
                         "at": s["at"].isoformat() + "Z" if isinstance(s.get("at"), datetime) else None})
    return {"count": len(rows), "total": total, "stamps": rows}


# ------------------------------------------------------------------ reminders

async def remind(db, user_id: str, slug: str, want: bool, tz: int = 0, now: Optional[datetime] = None,
                 lang: Optional[str] = None) -> dict:
    await get(db, slug)
    now = now or _utcnow()
    await db.celebration_reminders.update_one(
        {"_id": f"{user_id}:{slug}"},
        {"$set": {"user_id": ObjectId(user_id), "slug": slug, "on": bool(want),
                  "tz": max(-720, min(840, int(tz or 0))), "at": now,
                  "lang": lang if isinstance(lang, str) and LANG.match(lang) else "en"}},
        upsert=True)
    return {"reminding": bool(want)}


def _reminder_due(c: dict, tz: int, now: datetime, sent: List[str]) -> Optional[str]:
    local = now + timedelta(minutes=tz)
    if not (REMIND_HOURS[0] <= local.hour < REMIND_HOURS[1]):
        return None
    start = _start(c)
    if not settled(c):
        return None                                   # a guessed date never sends a reminder
    if local.date() == start - timedelta(days=1) and "eve" not in sent:
        return "eve"
    if local.date() == start and "day" not in sent:
        return "day"
    return None


async def send_reminders(db, now: Optional[datetime] = None) -> int:
    """Pushes for people who tapped Remind me: the eve and the day, in their own
    morning, never for a guessed date. The push leaves the event loop (requests)."""
    import asyncio
    from app.services import expo
    if not await on(db):
        return 0
    now = now or _utcnow()
    soon = [c async for c in db.celebrations.find(_visible_filter())
            if -1 <= (_start(c) - now.date()).days <= 2]
    by_slug = {c["_id"]: c for c in soon}
    if not by_slug:
        return 0
    sent = 0
    async for r in db.celebration_reminders.find({"slug": {"$in": list(by_slug)}, "on": True}):
        c = by_slug[r["slug"]]
        which = _reminder_due(c, int(r.get("tz") or 0), now, r.get("sent") or [])
        if not which:
            continue
        res = await db.celebration_reminders.update_one({"_id": r["_id"], "sent": {"$ne": which}},
                                                        {"$addToSet": {"sent": which}})
        if res.modified_count != 1:
            continue                                  # another run got there first
        u = await db.users.find_one({"_id": r["user_id"], "is_active": {"$ne": False}}, {"expo_push_tokens": 1})
        title = f"{c['title']} is tomorrow" if which == "eve" else f"Today: {c['title']}"
        g = c.get("greetings") if isinstance(c.get("greetings"), dict) else {}
        body = g.get(r.get("lang") or "en") or g.get("en") or c.get("greeting_default") or "Open Wano to celebrate"
        for token in ((u or {}).get("expo_push_tokens") or [])[:5]:
            try:
                await asyncio.to_thread(expo.send_push_message, token, body, {"type": "celebration", "slug": c["_id"]}, title, None)
            except Exception:
                logger.warning("celebration reminder push did not send")
        sent += 1
    return sent


# ------------------------------------------------------------------ admin

ADMIN_FIELDS = ("title", "date", "days", "date_is", "confirmed", "kind", "countries", "hashtag", "greetings",
                "challenge_id", "ready", "paused", "adult_shelf", "faith", "note")


async def import_seed(db, admin_id: Optional[str] = None) -> dict:
    """Adds entries that aren't there yet, and gives any entry without one its ready-made
    English greeting (greeting_default, used when the team hasn't written one). Never
    changes anything the team has edited."""
    added = filled = 0
    now = _utcnow()
    for r in seed_rows():
        doc = {"_id": r["slug"], "title": r["title"], "date": r["date"], "days": int(r.get("days") or 1),
               "date_is": r.get("date_is") or "fixed", "confirmed": r.get("date_is", "fixed") == "fixed",
               "kind": r.get("kind"), "countries": r.get("countries") or [], "hashtag": r.get("hashtag"),
               "art": r.get("art"), "flag": r.get("flag"), "note": r.get("note"),
               "adult_shelf": bool(r.get("adult_shelf")), "faith": bool(r.get("faith")),
               "greetings": {}, "greeting_default": r.get("greeting_en"), "challenge_id": None,
               "ready": False, "paused": False,
               "created_at": now, "updated_at": now}
        try:
            await db.celebrations.insert_one(doc)
            added += 1
        except DuplicateKeyError:
            if r.get("greeting_en"):
                res = await db.celebrations.update_one({"_id": r["slug"], "greeting_default": {"$exists": False}},
                                                       {"$set": {"greeting_default": r["greeting_en"]}})
                filled += res.modified_count
    _lights_cache.clear()
    return {"added": added, "filled": filled, "total": await db.celebrations.count_documents({})}


def _admin_row(c: dict) -> dict:
    out = {k: c.get(k) for k in ADMIN_FIELDS}
    out["slug"] = c["_id"]
    out["art"] = f"/api/v1/celebrations/art/{c['art']}" if c.get("art") else None
    out["art_photo"] = photo_url(c["_id"])
    out["challenge_id"] = str(c["challenge_id"]) if c.get("challenge_id") else None
    out["settled"] = settled(c)
    out["greeting_default"] = c.get("greeting_default")
    return out


async def admin_list(db) -> List[dict]:
    return [_admin_row(c) async for c in db.celebrations.find({}).sort([("date", 1), ("title", 1)])]


def _clean(v, n: int) -> str:
    from app.services.messages import clean_text
    return clean_text(v)[:n].strip() if isinstance(v, str) else ""


async def admin_save(db, admin_id: str, slug: str, body: dict) -> dict:
    c = await db.celebrations.find_one({"_id": slug})
    if not c:
        raise CelebrationError("missing", "Not found", 404)
    s: dict = {}
    if "title" in body:
        t = _clean(body["title"], 80)
        if not t:
            raise CelebrationError("bad", "A title is needed")
        s["title"] = t
    if "date" in body:
        try:
            date.fromisoformat(str(body["date"]))
        except ValueError:
            raise CelebrationError("bad", "Date must look like 2027-01-19")
        s["date"] = str(body["date"])
    if "days" in body:
        d = int(body["days"]) if str(body["days"]).isdigit() else 0
        if not 1 <= d <= 62:
            raise CelebrationError("bad", "Days must be 1 to 62")
        s["days"] = d
    if "date_is" in body:
        if body["date_is"] not in DATE_IS:
            raise CelebrationError("bad", "Date is: fixed, moon or confirm")
        s["date_is"] = body["date_is"]
    if "kind" in body:
        if body["kind"] not in KINDS:
            raise CelebrationError("bad", "Unknown kind")
        s["kind"] = body["kind"]
    if "countries" in body:
        cs = body["countries"] if isinstance(body["countries"], list) else []
        cs = sorted({str(x).upper() for x in cs})
        if len(cs) > 60 or any(not ISO2.match(x) for x in cs):
            raise CelebrationError("bad", "Countries are two-letter codes like UG")
        s["countries"] = cs
    if "hashtag" in body:
        h = str(body["hashtag"] or "").lstrip("#")
        if not TAG.match(h):
            raise CelebrationError("bad", "Hashtag: 2 to 30 letters, numbers or _")
        s["hashtag"] = h
    if "greetings" in body:
        g = body["greetings"] if isinstance(body["greetings"], dict) else {}
        out = {}
        for k, v in g.items():
            if not LANG.match(str(k)):
                raise CelebrationError("bad", "Greeting languages are codes like en, am, sw")
            t = " ".join(_clean(v, 120).split())
            from app.services.messages import has_link
            if has_link(t):
                raise CelebrationError("bad", "Greetings can't have links")
            if t:
                out[str(k)] = t
        s["greetings"] = out
    if "challenge_id" in body:
        v = body["challenge_id"]
        if v in (None, ""):
            s["challenge_id"] = None
        elif ObjectId.is_valid(str(v)) and await db.challenges.find_one({"_id": ObjectId(str(v))}, {"_id": 1}):
            s["challenge_id"] = ObjectId(str(v))
        else:
            raise CelebrationError("bad", "No such challenge")
    for k in ("confirmed", "ready", "paused", "adult_shelf", "faith"):
        if k in body:
            s[k] = body[k] is True
    if "note" in body:
        s["note"] = _clean(body["note"], 300)
    merged = {**c, **s}
    moved = ("date" in s and s["date"] != c.get("date")) or ("date_is" in s and s["date_is"] != c.get("date_is", "fixed"))
    if moved and merged.get("date_is") != "fixed" and "confirmed" not in body:
        s["confirmed"] = False                          # a moved guessed date needs confirming again
    s["updated_at"] = _utcnow()
    s["updated_by"] = ObjectId(admin_id) if ObjectId.is_valid(str(admin_id)) else None
    await db.celebrations.update_one({"_id": slug}, {"$set": s})
    _lights_cache.pop(slug, None)
    return _admin_row(await db.celebrations.find_one({"_id": slug}))
