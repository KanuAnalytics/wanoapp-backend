"""offline_pack (Dec 2026, app 2.3.83): "Watch without data".

Data is the biggest cost of being online in much of Africa. On Wi-Fi the app
downloads today's pack, a handful of short trending videos from the viewer's
country, and plays them later with no data at all (on the bus, when the bundle
runs out). This picks the pack and asks Cloudflare Stream for MP4 copies.

- PACK_SIZE videos, each at most MAX_SECONDS long: trending in the country first;
  public, live, not held or removed, from creators who may be shown publicly
  (16+ with a known birthday) and never reach-limited.
- One pack per country per day, rebuilt at most every REBUILD_HOURS. Cloudflare
  makes each MP4 once (POST /stream/{uid}/downloads); a video that isn't ready
  yet simply isn't in the pack until it is.
- The app downloads only on Wi-Fi, only for people who turned "Save videos for no
  data" on, and keeps only the newest pack (old files are deleted), so it never
  eats mobile data or fills the phone.
- Cost (pressure test): every MP4 a phone downloads is Cloudflare delivery minutes,
  watched or not. So it is opt-in, the pack is small (8 videos, at most 60 s), and
  a phone only takes a new pack when the last one was actually watched.
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import List, Optional

from bson import ObjectId

logger = logging.getLogger(__name__)

SWITCH = "offline_pack"
PACK_SIZE = 8
MAX_SECONDS = 60
CANDIDATES = 40
ASK_PER_BUILD = 12
CHECK_PER_BUILD = 12
REBUILD_HOURS = 6
# Lean (Dec 2026): at most this many phones get a pack a day, whatever Wano's size.
# 200 phones x 8 videos x <=60 s = at most 1,600 Cloudflare minutes a day (~$1.60).
DAILY_PHONES = 200
GUEST_SHARE = 4            # phones not signed in get at most 1/4 of the day's packs, so made-up phone ids can't use them all
SHORT_PACK_MINUTES = 15    # a pack with fewer than PACK_SIZE videos is still kept this long (no rebuild on every open)
HOST = "https://videodelivery.net"


def mp4_url(uid: str) -> str:
    return f"{HOST}/{uid}/downloads/default.mp4"


def _now() -> datetime:
    return datetime.utcnow()


async def _candidates(db, country: Optional[str]) -> List[dict]:
    from app.services import guest_safe, trending
    from app.services.video_posts import post_stream_uid
    top = await trending.top(db, country=country, limit=CANDIDATES)
    ids = [d["_id"] for d in top]
    if not ids:
        return []
    docs = {d["_id"]: d async for d in db.videos.find(
        {"_id": {"$in": ids}, "media_type": {"$ne": "photo"}, "moderation.state": {"$nin": ["held", "removed"]},
         "is_active": True, "privacy": "public",
         "reach_limited": {"$ne": True}},
        {"creator_id": 1, "duration": 1, "remoteUrl_CF": 1, "remoteUrl": 1, "stream_uid": 1, "offline_mp4": 1,
         "offline_asked_at": 1, "urls": 1, "title": 1, "description": 1, "created_at": 1})}
    creators = {d.get("creator_id") for d in docs.values()}
    people = {u["_id"]: u async for u in db.users.find(
        {"_id": {"$in": list(creators)}}, {"date_of_birth": 1, "is_active": 1, "is_banned": 1, "deleted_at": 1,
                                          "username": 1, "display_name": 1, "profile_picture": 1})}
    out = []
    for i in ids:
        d = docs.get(i)
        if not d:
            continue
        dur = d.get("duration")
        if not isinstance(dur, (int, float)) or not (0 < dur <= MAX_SECONDS):
            continue
        uid = d.get("stream_uid") or post_stream_uid(d.get("remoteUrl_CF"), d.get("remoteUrl"))
        u = people.get(d.get("creator_id"))
        if not uid or not guest_safe.public_ok(u):
            continue
        d["_uid"], d["_user"] = uid, u
        out.append(d)
    return out


async def _ask_and_check(db, cands: List[dict]) -> None:
    """Ask Cloudflare for MP4s not asked yet, and check ones that were asked a while ago."""
    from app.services import tv_cf
    asked = checked = 0
    for d in cands:
        state = d.get("offline_mp4")
        try:
            if state == "ready":
                continue
            if state is None and asked < ASK_PER_BUILD:
                asked += 1
                res = await asyncio.to_thread(tv_cf.enable_download, d["_uid"])
            elif state == "asked" and checked < CHECK_PER_BUILD:
                checked += 1
                res = await asyncio.to_thread(tv_cf.download_status, d["_uid"])
            else:
                continue
        except Exception as e:                       # Cloudflare down or not set up: try next time
            logger.info("offline pack: %s", e)
            continue
        new = "ready" if res.get("ready") else "asked"
        d["offline_mp4"] = new
        await db.videos.update_one({"_id": d["_id"]}, {"$set": {"offline_mp4": new, "offline_asked_at": _now()}})


def _item(d: dict) -> dict:
    from app.services import thumbnails
    u = d.get("_user") or {}
    return {"id": str(d["_id"]), "url": mp4_url(d["_uid"]), "thumbnail": thumbnails.best_thumbnail(d),
            "title": d.get("title") if isinstance(d.get("title"), str) else None,
            "description": (d.get("description") or "")[:300] if isinstance(d.get("description"), str) else "",
            "duration": float(d.get("duration") or 0),
            "user": {"username": u.get("username"), "display_name": u.get("display_name"),
                     "profile_picture": u.get("profile_picture")}}


async def take_daily_slot(db, viewer: Optional[str]) -> bool:
    """True when this phone may get today's pack: it already has a slot today, or one is free.
    A viewer starting "d:" (a phone id, not signed in) only gets one of the guests' share."""
    if not viewer:
        return False
    day = _now().strftime("%Y-%m-%d")
    if await db.offline_pack_phones.find_one({"_id": f"{day}:{viewer}"}, {"_id": 1}):
        return True
    guest = viewer.startswith("d:")
    inc = {"phones": 1, **({"guests": 1} if guest else {})}
    counter = await db.offline_pack_daily.find_one_and_update(
        {"_id": day}, {"$inc": inc}, upsert=True, return_document=True) or {}
    too_many = (counter.get("phones") or 0) > DAILY_PHONES or \
        (guest and (counter.get("guests") or 0) > max(1, DAILY_PHONES // GUEST_SHARE))
    if too_many:
        await db.offline_pack_daily.update_one({"_id": day}, {"$inc": {**{k: -1 for k in inc}, "turned_away": 1}})
        return False
    try:
        await db.offline_pack_phones.insert_one({"_id": f"{day}:{viewer}", "at": _now()})
    except Exception:
        pass
    return True


async def pack(db, country: Optional[str]) -> dict:
    c = (country or "").upper()[:2] or "XX"
    day = _now().strftime("%Y-%m-%d")
    key = f"{day}:{c}"
    cached = await db.offline_packs.find_one({"_id": key})
    age = _now() - cached["built_at"] if cached and isinstance(cached.get("built_at"), datetime) else None
    fresh = age is not None and (
        (age < timedelta(hours=REBUILD_HOURS) and len(cached.get("items") or []) >= PACK_SIZE)
        or age < timedelta(minutes=SHORT_PACK_MINUTES))
    if fresh:
        # Anything removed, held or made private since the pack was built leaves it at once.
        ids = [ObjectId(i["id"]) for i in cached["items"] if ObjectId.is_valid(i.get("id", ""))]
        still = {str(d["_id"]) async for d in db.videos.find(
            {"_id": {"$in": ids}, "is_active": True, "privacy": "public",
             "moderation.state": {"$nin": ["held", "removed"]}}, {"_id": 1})}
        return {"pack": key, "items": [i for i in cached["items"] if i["id"] in still]}
    cands = await _candidates(db, c if c != "XX" else None)
    await _ask_and_check(db, cands)
    items = [_item(d) for d in cands if d.get("offline_mp4") == "ready"][:PACK_SIZE]
    await db.offline_packs.update_one({"_id": key}, {"$set": {"items": items, "built_at": _now()}}, upsert=True)
    return {"pack": key, "items": items}
