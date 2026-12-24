"""Tune my feed and hop between countries (app 2.3.82). Two switches, off by default.

"feed_tune": people say what they want more and less of: post categories
(Comedy, Music, Faith...), "politics" (less only), and countries. For You then
drops posts in a "less" category (and political posts for "less politics"), and
puts posts in a "more" category or from a "more" country first among the posts
it already picked for them. It never adds anything For You wouldn't show, so a
tune can't be used to dig up held, private or adults-only posts.

"country_hop": the countries with enough new posts to fill a feed
(MIN_POSTS public posts in DAYS days), each with its own newest-first feed
(GET /feed?country=UG). The post's country is its creator's country when it
was posted.
"""

import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from bson import ObjectId
from fastapi import HTTPException

TUNE_SWITCH = "feed_tune"
HOP_SWITCH = "country_hop"
MAX_PICKS = 10
MIN_POSTS = 20
DAYS = 14
COUNTRIES_CACHE_SECONDS = 600
_countries_cache: list = [0.0, None]


def topics() -> List[dict]:
    from app.services import points
    labels = {**points.ALL_CATEGORIES, **points.MORE_LABELS}
    out = [{"key": k, "label": labels.get(k, k)} for k in points.MORE_ORDER if k in labels]
    out.append({"key": "politics", "label": "Politics", "less_only": True})
    return out


def _valid_topics() -> set:
    return {t["key"] for t in topics()}


def _valid_country(c) -> bool:
    from app.services.feed_extras import COUNTRY_NAMES
    return isinstance(c, str) and c.upper() in COUNTRY_NAMES


def clean(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    ok = _valid_topics()

    def picks(key, allowed):
        v = raw.get(key)
        seen = []
        for x in v if isinstance(v, list) else []:
            if isinstance(x, str) and x in allowed and x not in seen:
                seen.append(x)
        return seen[:MAX_PICKS]

    more = [k for k in picks("more", ok) if k != "politics"]
    less = [k for k in picks("less", ok) if k not in more]
    countries = []
    for c in raw.get("countries") if isinstance(raw.get("countries"), list) else []:
        if _valid_country(c) and c.upper() not in countries:
            countries.append(c.upper())
    return {"more": more, "less": less, "countries": countries[:MAX_PICKS]}


async def get(db, me_id: str) -> dict:
    u = await db.users.find_one({"_id": ObjectId(me_id)}, {"feed_tune": 1}) or {}
    from app.services.feed_extras import COUNTRY_NAMES
    return {"tune": clean(u.get("feed_tune")), "topics": topics(),
            "countries": [{"code": c, "name": n} for c, n in COUNTRY_NAMES.items()]}


async def put(db, me_id: str, raw: dict) -> dict:
    t = clean(raw)
    await db.users.update_one({"_id": ObjectId(me_id)}, {"$set": {"feed_tune": t, "feed_tune_at": datetime.utcnow()}})
    return {"tune": t}


def active(user: dict) -> Optional[dict]:
    t = clean((user or {}).get("feed_tune"))
    return t if (t["more"] or t["less"] or t["countries"]) else None


# Posts without a points category still get a topic from their own words: a
# hashtag or a plain word in the caption. Only clear words, so a stray "church"
# in a comedy skit is the worst it gets; the category always wins.
TOPIC_WORDS: Dict[str, set] = {
    "comedy": {"comedy", "funny", "skit", "skits", "prank", "joke", "jokes", "lol", "comedian", "laugh"},
    "music": {"music", "song", "songs", "dance", "dancing", "dancer", "afrobeats", "amapiano", "gospelmusic",
              "bongo", "singer", "singing", "cover", "dancechallenge", "dj"},
    "food_culture": {"food", "cooking", "recipe", "recipes", "cook", "kitchen", "rolex", "jollof", "chapati",
                     "matooke", "culture", "tradition", "traditional"},
    "learn_news": {"learn", "education", "tutorial", "howto", "tips", "lesson", "school", "study"},
    "local_news": {"news", "breaking", "update", "updates"},
    "film": {"film", "movie", "movies", "documentary", "shortfilm", "trailer", "nollywood", "series"},
    "sports": {"football", "soccer", "sports", "sport", "goal", "goals", "basketball", "boxing", "athletics",
               "afcon", "match"},
    "fashion_beauty": {"fashion", "style", "outfit", "makeup", "beauty", "hair", "hairstyle", "nails", "ootd"},
    "health": {"health", "fitness", "workout", "gym", "wellness", "diet", "exercise"},
    "nature_travel": {"travel", "nature", "safari", "tourism", "wildlife", "beach", "hiking", "visit"},
    "faith": {"faith", "church", "prayer", "pray", "jesus", "god", "gospel", "bible", "worship", "islam",
              "quran", "mosque", "sermon", "blessed"},
    "family": {"family", "kids", "baby", "parenting", "mom", "mum", "dad", "wedding", "marriage", "couple"},
    "farming_animals": {"farming", "farm", "farmer", "agriculture", "poultry", "goats", "cows", "animals",
                        "crops", "harvest"},
    "diaspora": {"diaspora", "abroad", "london", "usa", "uk", "canada", "dubai"},
    "business_skills": {"business", "hustle", "entrepreneur", "money", "sales", "marketing", "skills", "career"},
    "tech_gaming": {"tech", "technology", "gaming", "gamer", "game", "phone", "iphone", "coding", "ai"},
}
_TOKEN = None


def topics_of(doc: dict) -> set:
    """The post's topics: its category if it has one, else words from its caption and hashtags."""
    cat = doc.get("category")
    if isinstance(cat, str) and cat:
        return {cat}
    global _TOKEN
    if _TOKEN is None:
        import re
        _TOKEN = re.compile(r"[a-z]+")
    text = " ".join(str(doc.get(k) or "") for k in ("title", "description")).lower()
    words = set(_TOKEN.findall(text))
    tags = doc.get("hashtags")
    if isinstance(tags, list):
        words |= {str(h).lower().lstrip("#") for h in tags if isinstance(h, str)}
    return {k for k, ws in TOPIC_WORDS.items() if words & ws}


async def apply(db, queues: Dict[str, list], tune: dict) -> None:
    """Drop "less", put "more" first, in every source queue (in place)."""
    ids = list({d["_id"] for q in queues.values() for d in q})
    if not ids:
        return
    info = {d["_id"]: d async for d in db.videos.find(
        {"_id": {"$in": ids}}, {"category": 1, "country": 1, "political": 1, "title": 1, "description": 1,
                                "hashtags": 1})}
    less, more, countries = set(tune["less"]), set(tune["more"]), set(tune["countries"])
    no_politics = "politics" in less
    topics = {i: topics_of(d) for i, d in info.items()}

    def dropped(d) -> bool:
        i = info.get(d["_id"]) or {}
        return bool(topics.get(d["_id"], set()) & less) or (no_politics and i.get("political") is True)

    def liked(d) -> bool:
        i = info.get(d["_id"]) or {}
        return bool(topics.get(d["_id"], set()) & more) or ((i.get("country") or "").upper() in countries)

    for k, q in queues.items():
        kept = [d for d in q if not dropped(d)]
        queues[k] = [d for d in kept if liked(d)] + [d for d in kept if not liked(d)]


# ------------------------------------------------------------------ countries
# A country is listed when its feed would really be full: MIN_POSTS posts after
# counting at most PER_CREATOR_COUNTED per creator (the New feed spreads out
# creators who post a lot), from at least MIN_CREATORS creators.
MIN_CREATORS = 5
PER_CREATOR_COUNTED = 5


async def unknown_country_creators(db) -> List[ObjectId]:
    """Creators with no country saved. Their older posts were stamped "NG" by
    default, so they're kept out of country feeds and the country list."""
    hit = _unknown_cache
    if hit[1] is not None and time.monotonic() - hit[0] < COUNTRIES_CACHE_SECONDS:
        return hit[1]
    ids = [u["_id"] async for u in db.users.find(
        {"$or": [{"localization.country": {"$exists": False}}, {"localization.country": None},
                 {"localization.country": ""}]}, {"_id": 1}).limit(20000)]
    _unknown_cache[0], _unknown_cache[1] = time.monotonic(), ids
    return ids


_unknown_cache: list = [0.0, None]


async def countries(db, now: Optional[datetime] = None) -> List[dict]:
    if _countries_cache[1] is not None and time.monotonic() - _countries_cache[0] < COUNTRIES_CACHE_SECONDS:
        return _countries_cache[1]
    from app.services.creators import _showable
    from app.services.feed_extras import COUNTRY_NAMES
    now = now or datetime.utcnow()
    match = {**_showable(), "political": {"$ne": True}, "created_at": {"$gte": now - timedelta(days=DAYS)},
             "country": {"$type": "string"}}
    unknown = await unknown_country_creators(db)
    if unknown:
        match["creator_id"] = {"$nin": unknown}
    rows = await db.videos.aggregate([
        {"$match": match},
        {"$group": {"_id": {"c": {"$toUpper": "$country"}, "u": "$creator_id"}, "n": {"$sum": 1}}},
        {"$group": {"_id": "$_id.c", "posts": {"$sum": {"$min": ["$n", PER_CREATOR_COUNTED]}},
                    "creators": {"$sum": 1}}},
        {"$match": {"posts": {"$gte": MIN_POSTS}, "creators": {"$gte": MIN_CREATORS}}},
        {"$sort": {"posts": -1}},
    ]).to_list(length=80)
    out = [{"code": r["_id"], "name": COUNTRY_NAMES[r["_id"]], "posts": r["posts"], "creators": r["creators"]}
           for r in rows if isinstance(r.get("_id"), str) and r["_id"] in COUNTRY_NAMES]
    _countries_cache[0], _countries_cache[1] = time.monotonic(), out
    return out


def clear_cache():
    _countries_cache[0], _countries_cache[1] = 0.0, None
    _unknown_cache[0], _unknown_cache[1] = 0.0, None


def country_param(c) -> str:
    if not _valid_country(c):
        raise HTTPException(status_code=400, detail="Unknown country")
    return c.upper()


async def ensure_indexes(db):
    try:
        await db.videos.create_index([("country", 1), ("created_at", -1)], name="videos_country_created_at")
    except Exception:
        pass
