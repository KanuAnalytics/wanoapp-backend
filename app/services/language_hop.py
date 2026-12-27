"""language_hop (Jan 2027, app 2.3.84): watch videos in one spoken language, and say
which language you speak in a post. Switch "language_hop", off by default.

Why: Wano says its feeds are built "around language and community". Country feeds
exist (country_hop); this adds the language half, so a Luganda, Swahili or Yoruba
speaker can open a feed of videos in their language wherever the creator lives.

Which posts are in a language:
- the creator said so when posting (or fixed it later): `spoken` = the code. That
  always wins, so a post marked Swahili never shows in the Luganda feed;
- otherwise a clear sign the creator gave: a hashtag naming the language (#luganda,
  #kiswahili) or the language a writing post says it's in (post_writing).
Untagged posts are in no language feed: guessing from audio or text would put the
wrong posts in front of people. English isn't offered as a feed (it is most posts).

Pressure points:
- a troll can't push posts into a language feed they aren't in by tagging: a creator
  can only set the language on their own posts, three changes per post at most, and
  staff tools (reports, hold, remove) apply as everywhere else. The feed is built on
  the normal New feed rules: held, private, adults-only-for-guests and political posts
  stay out;
- a first-timer only sees languages whose feed is really full (MIN_POSTS posts from
  MIN_CREATORS creators in DAYS days), so they never open an empty feed;
- someone who gives up easily: picking a language when posting is one optional tap,
  and nothing is asked again.
"""

import re
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from bson import ObjectId
from fastapi import HTTPException

SWITCH = "language_hop"
MAX_CHANGES = 3
MIN_POSTS = 10
MIN_CREATORS = 3
PER_CREATOR_COUNTED = 5
DAYS = 30
CACHE_SECONDS = 600

# code, name shown in the app, words that mean this language in a hashtag or a
# writing post's language name (lowercase, no #).
LANGUAGES = [
    # East Africa
    ("sw", "Swahili", ["swahili", "kiswahili"]),
    ("lg", "Luganda", ["luganda"]),
    ("nyn", "Runyankole", ["runyankole", "runyankore"]),
    ("xog", "Lusoga", ["lusoga"]),
    ("teo", "Ateso", ["ateso"]),
    ("ach", "Acholi", ["acholi"]),
    ("ki", "Kikuyu", ["kikuyu", "gikuyu"]),
    ("luo", "Dholuo", ["dholuo"]),
    ("rw", "Kinyarwanda", ["kinyarwanda"]),
    ("rn", "Kirundi", ["kirundi"]),
    ("so", "Somali", ["somali"]),
    ("am", "Amharic", ["amharic"]),
    ("om", "Oromo", ["oromo", "afaanoromoo"]),
    ("ti", "Tigrinya", ["tigrinya"]),
    # West Africa
    ("pcm", "Pidgin", ["pidgin", "naijapidgin"]),
    ("yo", "Yoruba", ["yoruba"]),
    ("ha", "Hausa", ["hausa"]),
    ("ig", "Igbo", ["igbo"]),
    ("tw", "Twi", ["twi", "akan"]),
    ("ee", "Ewe", ["ewe"]),
    ("ff", "Fula", ["fula", "fulani", "fulfulde", "pulaar"]),
    ("wo", "Wolof", ["wolof"]),
    ("bm", "Bambara", ["bambara"]),
    # Central and Southern Africa
    ("ln", "Lingala", ["lingala"]),
    ("kg", "Kikongo", ["kikongo"]),
    ("zu", "Zulu", ["zulu", "isizulu"]),
    ("xh", "Xhosa", ["xhosa", "isixhosa"]),
    ("af", "Afrikaans", ["afrikaans"]),
    ("st", "Sesotho", ["sesotho"]),
    ("tn", "Setswana", ["setswana"]),
    ("sn", "Shona", ["shona"]),
    ("ny", "Chichewa", ["chichewa", "nyanja"]),
    ("mg", "Malagasy", ["malagasy"]),
    # North Africa
    ("ar", "Arabic", ["arabic"]),
    ("ber", "Tamazight", ["tamazight", "amazigh"]),
    # The diaspora and beyond
    ("fr", "French", ["french", "francais", "français"]),
    ("pt", "Portuguese", ["portuguese", "portugues", "português"]),
    ("es", "Spanish", ["spanish", "espanol", "español"]),
    ("jam", "Patois", ["patois", "patwa"]),
    ("ht", "Haitian Creole", ["kreyol", "kreyòl"]),
    ("en", "English", []),
]
# The languages people in a country most likely speak, offered first when posting
# (the rest follow), so a first-timer finds theirs without scrolling 40 names.
COUNTRY_FIRST: Dict[str, List[str]] = {
    "UG": ["lg", "sw", "nyn", "xog", "teo", "ach", "en"], "KE": ["sw", "ki", "luo", "so", "en"],
    "TZ": ["sw", "en"], "RW": ["rw", "sw", "fr", "en"], "BI": ["rn", "fr", "sw"], "SO": ["so", "ar"],
    "ET": ["am", "om", "ti"], "ER": ["ti", "ar"], "SS": ["ar", "en"],
    "NG": ["pcm", "yo", "ha", "ig", "en"], "GH": ["tw", "ee", "en"], "SN": ["wo", "ff", "fr"],
    "ML": ["bm", "ff", "fr"], "CM": ["fr", "en", "pcm", "ff"], "CI": ["fr"],
    "CD": ["ln", "sw", "kg", "fr"], "CG": ["ln", "kg", "fr"],
    "ZA": ["zu", "xh", "af", "st", "tn", "en"], "ZW": ["sn", "en"], "MW": ["ny", "en"], "ZM": ["ny", "en"],
    "BW": ["tn", "en"], "LS": ["st", "en"], "MG": ["mg", "fr"],
    "MA": ["ar", "ber", "fr"], "DZ": ["ar", "ber", "fr"], "EG": ["ar"],
    "JM": ["jam", "en"], "HT": ["ht", "fr"], "BR": ["pt"], "CO": ["es"],
}
NAMES: Dict[str, str] = {c: n for c, n, _ in LANGUAGES}
WORDS: Dict[str, List[str]] = {c: w for c, _, w in LANGUAGES}
NO_FEED = {"en"}

_feeds_cache: list = [0.0, None]


def clean(code) -> str:
    c = str(code if isinstance(code, str) else "").strip().lower()
    if c not in NAMES:
        raise HTTPException(status_code=400, detail="Unknown language")
    return c


def choices(country: Optional[str] = None) -> List[dict]:
    """Every language, the viewer's country's languages first."""
    first = COUNTRY_FIRST.get(str(country or "").upper(), [])
    order = first + [c for c, _, _ in LANGUAGES if c not in first]
    return [{"code": c, "name": NAMES[c], "local": c in first} for c in order]


def _exact(words: List[str]) -> list:
    return [re.compile("^" + re.escape(w) + "$", re.IGNORECASE) for w in words]


def match(code: str) -> dict:
    """The Mongo condition for "this post is in `code`"."""
    words = WORDS.get(code) or []
    signs = []
    if words:
        rx = _exact(words)
        signs = [{"hashtags": {"$in": rx}}, {"writing.language": {"$in": rx}}]
    if not signs:
        return {"spoken": code}
    return {"$or": [{"spoken": code}, {"spoken": {"$exists": False}, "$or": signs}]}


async def prepare(db, spoken) -> dict:
    """Extra fields for a new post. Ignored while the switch is off (an app that
    sends it early posts normally); a made-up language is refused."""
    if spoken is None or spoken == "":
        return {}
    from app.services import creator_push
    if not await creator_push.on(db, SWITCH):
        return {}
    return {"spoken": clean(spoken)}


async def set_for_post(db, me_id: str, video_id: str, spoken) -> dict:
    """The creator sets or clears the spoken language of their own post."""
    if not ObjectId.is_valid(str(video_id)):
        raise HTTPException(status_code=400, detail="Invalid video id")
    v = await db.videos.find_one({"_id": ObjectId(str(video_id))},
                                 {"creator_id": 1, "spoken": 1, "spoken_changes": 1, "is_active": 1})
    if not v or v.get("is_active") is False:
        raise HTTPException(status_code=404, detail="Post not found")
    if str(v.get("creator_id")) != str(me_id):
        raise HTTPException(status_code=403, detail="Only the creator can change this")
    new = None if spoken in (None, "") else clean(spoken)
    if new == v.get("spoken"):
        return {"spoken": new, "changes_left": max(0, MAX_CHANGES - int(v.get("spoken_changes") or 0))}
    used = int(v.get("spoken_changes") or 0)
    if used >= MAX_CHANGES:
        raise HTTPException(status_code=429, detail="You've changed this post's language enough times")
    upd = {"$inc": {"spoken_changes": 1}}
    if new is None:
        upd["$unset"] = {"spoken": ""}
    else:
        upd["$set"] = {"spoken": new}
    res = await db.videos.update_one({"_id": v["_id"], "spoken_changes": v.get("spoken_changes")}, upd)
    if not getattr(res, "modified_count", 0):
        raise HTTPException(status_code=409, detail="Try again")
    return {"spoken": new, "changes_left": MAX_CHANGES - used - 1}


async def feeds(db, now: Optional[datetime] = None) -> List[dict]:
    """Languages whose feed is really full, most posts first."""
    hit = _feeds_cache
    if hit[1] is not None and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    from app.services.creators import _showable
    now = now or datetime.utcnow()
    base = {**_showable(), "political": {"$ne": True}, "privacy": "public",
            "created_at": {"$gte": now - timedelta(days=DAYS)}}
    out = []
    for code, name, _ in LANGUAGES:
        if code in NO_FEED:
            continue
        rows = [r async for r in db.videos.aggregate([
            {"$match": {"$and": [base, match(code)]}},
            {"$group": {"_id": "$creator_id", "n": {"$sum": 1}}},
        ])]
        posts = sum(min(int(r.get("n") or 0), PER_CREATOR_COUNTED) for r in rows)
        if posts >= MIN_POSTS and len(rows) >= MIN_CREATORS:
            out.append({"code": code, "name": name, "posts": posts})
    out.sort(key=lambda x: -x["posts"])
    hit[0], hit[1] = time.monotonic(), out
    return out


def reset_cache() -> None:
    _feeds_cache[0], _feeds_cache[1] = 0.0, None
