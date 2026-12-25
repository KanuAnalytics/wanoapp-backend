"""Suggested searches (Dec 2026, app 2.3.82). Behind "search_suggest", off.

What the search screen shows before anyone types, so it never looks empty:

- trending: hashtags people are posting this week. Country first (posts by
  creators in the viewer's country) when there are enough, then Wano-wide.
  A tag only counts when at least MIN_CREATORS different creators used it,
  so one person (or a few spam accounts) can't make their own tag trend.
  Posts that are political, held, removed, reach-limited or private never
  count, and tags with rude words or political words are left out.
- creators: accounts to follow. Active this fortnight (MIN_POSTS public
  posts), with real views, 16+ with a known birthday (the public rule), not
  already followed, not blocked either way, not the viewer. Country first.
- challenges: live challenge hashtags (people join these).

Recent searches stay on the phone only; the server never stores what people
search for. Results are cached per country for CACHE_SECONDS; the per-person
filters run after the cache.
"""

import re
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from bson import ObjectId

SWITCH = "search_suggest"
DAYS = 7
CREATOR_DAYS = 14
MIN_CREATORS = 3
MIN_POSTS = 2
MIN_VIEWS = 50
TAGS = 10
CREATORS = 8
COUNTRY_MIN_TAGS = 4
CACHE_SECONDS = 600
_cache: Dict[str, tuple] = {}


def clear_cache():
    _cache.clear()


def _cached(key):
    hit = _cache.get(key)
    return hit[1] if hit and hit[0] > time.monotonic() else None


def _store(key, value):
    _cache[key] = (time.monotonic() + CACHE_SECONDS, value)
    return value


def _posts(since: datetime) -> dict:
    from app.services.for_you import discover_filter
    return {**discover_filter(), "created_at": {"$gte": since},
            "moderation.state": {"$nin": ["held", "removed"]}}


def _tag_ok(tag: str) -> bool:
    from app.services import comment_guard, post_writing
    if not isinstance(tag, str) or not (2 <= len(tag.lstrip("#")) <= 40):
        return False
    words = tag.lstrip("#").replace("_", " ")
    if comment_guard.has_blocked_word(words, comment_guard.BLOCKED_WORDS) or post_writing.political(words):
        return False
    # Tags are glued together ("BobiWine2026", "election2026"): any political word
    # of 4+ letters inside one is enough (shorter ones like "anc" only as a whole part,
    # so #dance still trends).
    plain = post_writing._plain(tag).replace(" ", "").replace("_", "")
    parts = set(re.findall(r"[a-z]+", post_writing._plain(tag)))
    for w in post_writing.POLITICAL_WORDS:
        w2 = w.replace(" ", "").replace("-", "")
        if (len(w2) >= 4 and w2 in plain) or w2 in parts:
            return False
    rude = [w for w in comment_guard.BLOCKED_WORDS if len(w) >= 4]
    return not any(w in plain for w in rude)


async def _country_creators(db, cc: Optional[str]) -> Optional[List[ObjectId]]:
    if not cc:
        return None
    key = f"cc:{cc}"
    hit = _cached(key)
    if hit is not None:
        return hit
    ids = [u["_id"] async for u in db.users.find({"localization.country": {"$in": [cc, cc.upper()]}, "is_active": True},
                                                 {"_id": 1}).limit(5000)]
    return _store(key, ids)


async def _trending(db, creators: Optional[List[ObjectId]]) -> List[dict]:
    from app.services.hashtags import fold
    match = _posts(datetime.utcnow() - timedelta(days=DAYS))
    match["hashtags"] = {"$exists": True, "$ne": []}
    if creators is not None:
        match["creator_id"] = {"$in": creators}
    banned = await db.users.distinct("_id", {"$or": [{"is_active": False}, {"is_banned": True}]})
    if banned:
        match.setdefault("creator_id", {})["$nin"] = banned
    merged: Dict[str, dict] = {}
    async for r in db.videos.aggregate([
            {"$match": match},
            {"$project": {"hashtags": 1, "creator_id": 1, "views_count": 1}},
            {"$unwind": "$hashtags"},
            {"$match": {"hashtags": {"$type": "string"}}},
            {"$group": {"_id": "$hashtags", "posts": {"$sum": 1}, "creators": {"$addToSet": "$creator_id"},
                        "views": {"$sum": {"$ifNull": ["$views_count", 0]}}}},
            {"$sort": {"posts": -1}}, {"$limit": 3000}], maxTimeMS=5000):
        k = fold(r["_id"].lstrip("#"))
        m = merged.setdefault(k, {"tag": r["_id"].lstrip("#"), "posts": 0, "creators": set(), "views": 0})
        m["posts"] += int(r["posts"])
        m["creators"] |= set(r["creators"])
        m["views"] += int(r.get("views") or 0)
    rows = [m for m in merged.values() if len(m["creators"]) >= MIN_CREATORS and _tag_ok(m["tag"])]
    rows.sort(key=lambda m: (-len(m["creators"]), -m["views"], m["tag"]))
    return [{"tag": m["tag"], "posts": m["posts"], "creators": len(m["creators"])} for m in rows[:TAGS * 2]]


async def _creators(db, creators: Optional[List[ObjectId]]) -> List[dict]:
    from app.services import guest_safe
    from app.services.creators import _showable
    match = {**_showable(), "moderation.state": {"$nin": ["held", "removed"]},
             "created_at": {"$gte": datetime.utcnow() - timedelta(days=CREATOR_DAYS)}}
    if creators is not None:
        match["creator_id"] = {"$in": creators}
    rows = await db.videos.aggregate([
        {"$match": match},
        {"$sort": {"created_at": -1}},
        {"$group": {"_id": "$creator_id", "posts": {"$sum": 1}, "views": {"$sum": {"$ifNull": ["$views_count", 0]}},
                    "thumb": {"$first": "$urls.thumbnail"}, "video_id": {"$first": "$_id"}}},
        {"$match": {"posts": {"$gte": MIN_POSTS}, "views": {"$gte": MIN_VIEWS}}},
        {"$sort": {"views": -1}}, {"$limit": 200}], maxTimeMS=5000).to_list(200)
    by_id = {r["_id"]: r for r in rows}
    out = []
    async for u in db.users.find({"_id": {"$in": list(by_id)}, **guest_safe.public_filter()},
                                 {"username": 1, "display_name": 1, "profile_picture": 1, "date_of_birth": 1,
                                  "is_active": 1, "is_banned": 1, "deleted_at": 1, "blocked_users": 1,
                                  "followers_count": 1, "localization": 1}):
        if not guest_safe.public_ok(u) or not u.get("username"):
            continue
        r = by_id[u["_id"]]
        out.append({"id": str(u["_id"]), "username": u["username"], "display_name": u.get("display_name") or "",
                    "profile_picture": u.get("profile_picture"), "followers": int(u.get("followers_count") or 0),
                    "thumbnail": r.get("thumb"), "video_id": str(r["video_id"]), "views": int(r["views"]),
                    "_blocks": [str(x) for x in (u.get("blocked_users") or [])]})
    out.sort(key=lambda c: -c["views"])
    return out[:60]


async def _challenges(db) -> List[str]:
    from app.services.hashtags import _live_challenges
    return [t.lstrip("#") for t in await _live_challenges(db) if _tag_ok(t)][:5]


async def _for_country(db, cc: Optional[str]) -> dict:
    key = f"s:{cc or '-'}"
    hit = _cached(key)
    if hit is not None:
        return hit
    ids = await _country_creators(db, cc)
    local_tags = await _trending(db, ids) if ids else []
    world_tags = await _trending(db, None)
    local_people = await _creators(db, ids) if ids else []
    world_people = await _creators(db, None)
    return _store(key, {"local_tags": local_tags, "world_tags": world_tags,
                        "local_people": local_people, "world_people": world_people,
                        "challenges": await _challenges(db)})


def _merge(first: List[dict], then: List[dict], key: str, n: int, label_first: str, label_then: str) -> List[dict]:
    out, seen = [], set()
    for rows, label in ((first, label_first), (then, label_then)):
        for r in rows:
            k = str(r[key]).casefold()
            if k in seen:
                continue
            seen.add(k)
            out.append({**r, "where": label})
            if len(out) >= n:
                return out
    return out


async def suggestions(db, viewer: Optional[str]) -> dict:
    from app.services import home_ground
    me = None
    if viewer and ObjectId.is_valid(viewer):
        me = await db.users.find_one({"_id": ObjectId(viewer)}, {"localization": 1, "following": 1,
                                                                  "blocked_users": 1, "blocked_by": 1})
    cc = home_ground.country_of(me) if me else None
    data = await _for_country(db, cc)
    local_tags = data["local_tags"] if len(data["local_tags"]) >= COUNTRY_MIN_TAGS else []
    tags = _merge(local_tags, data["world_tags"], "tag", TAGS, "country", "wano")
    skip = set()
    if me:
        skip = {str(x) for x in (me.get("following") or [])} | {str(x) for x in (me.get("blocked_users") or [])} \
            | {str(x) for x in (me.get("blocked_by") or [])} | {str(me["_id"])}
    def ok(rows):
        return [{k: v for k, v in p.items() if k != "_blocks"} for p in rows
                if p["id"] not in skip and not (viewer and viewer in p["_blocks"])]
    people = _merge(ok(data["local_people"]), ok(data["world_people"]), "id", CREATORS, "country", "wano")
    return {"country": cc, "trending": tags, "challenges": data["challenges"], "creators": people}
