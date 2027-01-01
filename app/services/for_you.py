"""The For You feed: Recombee's personal picks blended with Wano's own sources,
then re-ranked with feed rules.

Sources (share of a page, for a viewer in the "mix" variant; "mix_plus", a test
inside the mix, uses SHARES_PLUS: more trending and Wano Picks):
  personal   ~70%  Recombee RecommendItemsToUser / RecommendNextItems
  fresh      ~15%  posts under 72 h old with few views, so new work gets tested
  trending   ~10%  last 7 days, ranked by engagement velocity
  following   ~5%  recent posts from creators the viewer follows
  local      ~10%  popular recent posts from creators in the viewer's city (when
                   they set one: PUT /users/me/city), taken from personal
The "control" variant is Recombee only, with the same feed rules, so the two
can be compared (FOR_YOU_MIX_ROLLOUT = percent of viewers in "mix").

Feed rules for every page:
  - nothing the viewer already watched (watch_history, 60 days)
  - nothing they were shown in the last 24 h (feed_impressions)
  - the same creator never twice in a row, and at most 2 times per page
  - the database decides what is showable (Recombee's copy can lag)
If Recombee is down, its share is filled from popular recent posts, so the
feed never goes empty.
"""

import asyncio
import hashlib
import logging
import math
import random
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from bson import ObjectId
from recombee_api_client.api_requests import RecommendItemsToUser, RecommendNextItems

from app.core.config import settings
from app.services.recombee_service import recombee_send
from app.services.recommendations import LEGACY_ANON_USER

logger = logging.getLogger(__name__)

WATCHED_LOOKBACK_DAYS = 60
WATCHED_MAX = 3000
IMPRESSION_LOOKBACK_HOURS = 24
# Newest first, so a very heavy day can't grow the exclusion list without end.
IMPRESSION_MAX = 1000
FRESH_MAX_AGE_HOURS = 72
FRESH_MAX_VIEWS = 500
TRENDING_DAYS = 7
FOLLOWING_DAYS = 14
MAX_PER_CREATOR = 2
DIVERSITY = 0.3
ROTATION_RATE = 0.5
# "recombee_tune" switch. Recombee counts every pick it hands us as "shown" and
# pushes it down next time (rotation). We ask for 5x the page and show a
# fifth, and already hide what the viewer saw in the last 24 h ourselves, so
# at 0.5 the best picks we never showed were pushed down on the next fresh
# page: personal picks were watched less than the plain popular backup
# (control, 7 days to Nov 15 2026: 15.8% vs 25.2% watched).
TUNED_ROTATION_RATE = 0.1
# How many picks to ask Recombee for, per post on the page. Asking for fewer
# answers faster ("recombee_fast" switch).
OVERFETCH = 5
FAST_OVERFETCH = 3

SHARES = {"fresh": 0.15, "trending": 0.10, "following": 0.05, "local": 0.10}
# "mix_plus" (test, Dec 2026). In the 7 days to 28 Dec, mix viewers finished 51%
# of trending posts and 19% of personal picks, and none of the brand-new ones;
# so: trending 0.10 -> 0.25, Wano Picks (posts the team chose, 7 days) 0.10,
# fresh 0.15 -> 0.10. Personal picks drop from ~70% to ~40% of a page.
SHARES_PLUS = {"fresh": 0.10, "trending": 0.25, "picks": 0.10, "following": 0.05, "local": 0.10}
MIX_VARIANTS = ("mix", "mix_plus")

# "fy_taste" switch (Dec 2026): learn from how this viewer actually watched in the
# last TASTE_HOURS, per creator. Watched to the end (or more) = a "love"; swiped
# away in the first moments = a "skip". Creators they keep finishing move up their
# queues; creators they skipped twice or more without ever finishing move to the
# back (never removed, so the feed can't run dry). Only the viewer's own watching
# counts, so nobody can push or bury a creator for anyone else.
TASTE_SWITCH = "fy_taste"
TASTE_HOURS = 72
TASTE_SCAN = 400
LOVE_AT = 0.9
SKIP_BELOW = 0.15
TIRED_SKIPS = 2
LOCAL_DAYS = 7
LOCAL_CREATORS = 3000


def _now():
    return datetime.now(timezone.utc)


def _aware(dt):
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def showable_filter() -> dict:
    return {
        "is_active": True,
        "privacy": "public",
        "isReadyToStream": {"$ne": False},
        "status": {"$nin": ["scheduled", "publishing", "cancelled"]},
    }


def discover_filter() -> dict:
    """showable_filter() for posts picked for people who don't follow the writer:
    political posts stay out (app/services/post_writing.py)."""
    from app.services.post_writing import NOT_POLITICAL
    # Posts showing another app's logo reach the creator's followers only (bring_in.py).
    return {**showable_filter(), **NOT_POLITICAL, "reach_limited": {"$ne": True}}


def mix_rollout() -> int:
    """Percent of viewers in "mix" (FOR_YOU_MIX_ROLLOUT, which a server setting can override)."""
    return max(0, min(100, int(getattr(settings, "FOR_YOU_MIX_ROLLOUT", 100))))


def plus_rollout() -> int:
    """Percent of mix viewers in "mix_plus" (FOR_YOU_PLUS_ROLLOUT)."""
    return max(0, min(100, int(getattr(settings, "FOR_YOU_PLUS_ROLLOUT", 50))))


def variant_for(viewer: str) -> str:
    rollout = mix_rollout()
    bucket = int(hashlib.sha256(viewer.encode()).hexdigest()[:8], 16) % 100
    if bucket >= rollout:
        return "control"
    # A second, independent bucket, so the split inside the mix doesn't follow
    # the first one (and changing one rollout never reshuffles the other).
    plus = int(hashlib.sha256(("plus:" + viewer).encode()).hexdigest()[:8], 16) % 100
    return "mix_plus" if plus < plus_rollout() else "mix"


# African countries and territories (ISO 3166 alpha-2). Under "feed_mix", viewers
# elsewhere (the diaspora) get Wano-wide trending, not their country's first.
AFRICA = frozenset("""DZ AO BJ BW BF BI CV CM CF TD KM CG CD CI DJ EG GQ ER SZ ET GA GM GH GN GW KE LS LR LY
MG MW ML MR MU MA MZ NA NE NG RW ST SN SC SL SO ZA SS SD TZ TG TN UG ZM ZW EH""".split())

# "feed_mix" switch: someone who follows this many accounts gets more room for
# their posts (FOLLOWING_SHARE_PLUS instead of SHARES["following"]).
FOLLOWS_FOR_MORE = 5
FOLLOWING_SHARE_PLUS = 0.15


def _quotas(limit: int, variant: str, follows_anyone: bool, has_city: bool = False,
            mix: bool = False, follows: int = 0, rng=None, guest: bool = False) -> Dict[str, int]:
    """Slots per source on one page.

    Without "feed_mix", a page of fewer than 6 posts gets no slots for the
    other sources: the app asks for 5, so the "mix" variant was all personal
    picks (Dec 2026: 0 following and 0 local posts shown in 7 days). With it,
    each source gets its share on average: a share of 0.15 of 5 posts is one
    slot on 3 pages in 4, chosen at random per page. At least one personal
    pick stays on every page, so Recombee keeps learning. Signed-out viewers
    get no "fresh" slots: brand-new posts are tested on people with an
    account, so a first visit isn't spent on untested posts."""
    if variant not in MIX_VARIANTS:
        return {"personal": limit}
    shares = dict(SHARES_PLUS if variant == "mix_plus" else SHARES)
    if mix and follows >= FOLLOWS_FOR_MORE:
        shares["following"] = FOLLOWING_SHARE_PLUS
    q = {}
    for src, share in shares.items():
        if src == "following" and not follows_anyone:
            continue
        if src == "local" and not has_city:
            continue
        if src == "fresh" and mix and guest:
            continue
        if limit >= 6:
            q[src] = max(1, round(share * limit))
        elif mix and limit >= 2:
            exp = share * limit
            whole = int(exp)
            q[src] = whole + (1 if (rng or random).random() < exp - whole else 0)
        else:
            q[src] = 0
    if mix and limit >= 2:
        # Never more than limit - 1 for the others: drop the least-watched first.
        for src in ("fresh", "local", "picks", "trending", "following"):
            while sum(q.values()) > limit - 1 and q.get(src, 0) > 0:
                q[src] -= 1
    q["personal"] = max(0, limit - sum(q.values()))
    return q


def _slot_plan(limit: int, quotas: Dict[str, int]) -> List[str]:
    """Spread the non-personal slots evenly through the page."""
    plan = ["personal"] * limit
    taken = set()
    for src in ("fresh", "trending", "picks", "following", "local"):
        k = quotas.get(src, 0)
        for i in range(k):
            pos = min(limit - 1, max(1, round((i + 1) * limit / (k + 1))))
            while pos in taken and pos < limit - 1:
                pos += 1
            while pos in taken and pos > 0:
                pos -= 1
            if pos not in taken:
                taken.add(pos)
                plan[pos] = src
    return plan


# ------------------------------------------------------------------ candidates

async def _personal(viewer: str, scenario: str, count: int, next_recomm_id: Optional[str],
                    user_tags: List[str]):
    """(ids, recomm_id) from Recombee; ([], None) if it fails."""
    from app.services import recombee_service
    from recombee_api_client.exceptions import ApiTimeoutException
    tuned = await recombee_service.tune_on()
    limit_ms = await recombee_service.read_timeout_ms()
    if next_recomm_id:
        # The next page of a chain. If Recombee no longer knows the chain (an
        # app holding an id from before a region move, or one past its 30
        # minutes), start a fresh one instead of serving no picks at all.
        try:
            req = RecommendNextItems(next_recomm_id, count)
            req.timeout = limit_ms
            result = await recombee_send(req) or {}
            ids = [r.get("id") for r in result.get("recomms", []) if ObjectId.is_valid(r.get("id", ""))]
            return ids, result.get("recommId")
        except ApiTimeoutException:
            if recombee_service.quick_on():
                # Recombee is slow right now: asking again would make the
                # person wait twice. Wano's own picks fill this page.
                logger.info("Recombee next page timed out; filling from Wano's own sources")
                return [], None
            logger.info("Recombee chain %s not usable; starting a fresh one", next_recomm_id[:40])
        except Exception:
            logger.info("Recombee chain %s not usable; starting a fresh one", next_recomm_id[:40])
    try:
        kw = dict(
            scenario=scenario, cascade_create=True,
            rotation_rate=TUNED_ROTATION_RATE if tuned else ROTATION_RATE,
            diversity=DIVERSITY,
            filter="'is_active' == true AND 'privacy' == \"public\" AND 'is_ready_to_stream' == true",
        )
        if user_tags:
            kw["booster"] = "if size(intersection(context_user[\"tags\"], 'hashtags')) > 0 then 1.5 else 1"
        req = RecommendItemsToUser(viewer, count, **kw)
        req.timeout = limit_ms
        result = await recombee_send(req) or {}
        ids = [r.get("id") for r in result.get("recomms", []) if ObjectId.is_valid(r.get("id", ""))]
        return ids, result.get("recommId")
    except Exception:
        logger.warning("Recombee recommendation failed; filling from Wano's own sources")
        return [], None


async def _docs_for(db, ids: List[str], excluded: set) -> List[dict]:
    oids = [ObjectId(i) for i in ids if i not in excluded]
    if not oids:
        return []
    docs = await db.videos.find({"_id": {"$in": oids}, **discover_filter()},
                                {"creator_id": 1, "created_at": 1}).to_list(length=len(oids))
    by_id = {str(d["_id"]): d for d in docs}
    return [by_id[i] for i in ids if i in by_id]


async def _fresh(db, excluded_oids, own, country=None) -> List[dict]:
    """New posts getting their first viewers (app/services/creators.py): the
    least-seen first, then the ones people watched, streak creators higher.
    country: the viewer's, so new creators' first posts reach their own people first."""
    from app.services import creators
    return (await creators.first_viewers(db, excluded_oids, own, country))[:60]


async def _trending(db, excluded_oids, own, country=None) -> List[dict]:
    """Momentum-ranked trending (app/services/trending.py), viewer's country first."""
    from app.services import trending
    return await trending.top(db, country=country, limit=40, exclude_oids=excluded_oids, exclude_creator=own)


async def _picks(db, excluded: set, own) -> List[dict]:
    """Current Wano Picks (Admin > Wano Picks, 7 days each), newest pick first."""
    now = datetime.utcnow()
    rows = await db.picks.find({"active": True, "until": {"$gt": now}}, {"video_id": 1}).sort("at", -1).to_list(40)
    ids = [str(r["video_id"]) for r in rows if isinstance(r.get("video_id"), ObjectId)]
    docs = await _docs_for(db, ids, excluded)
    return [d for d in docs if own is None or d.get("creator_id") != own]


async def _local(db, city_key: str, excluded_oids, own) -> List[dict]:
    """Popular recent posts by creators in the viewer's city."""
    ids = [u["_id"] async for u in db.users.find(
        {"localization.city_key": city_key, "is_active": {"$ne": False}}, {"_id": 1}).limit(LOCAL_CREATORS)]
    ids = [i for i in ids if i != own]
    if not ids:
        return []
    q = {**discover_filter(), "moderation.state": {"$nin": ["held", "removed"]}, "creator_id": {"$in": ids},
         "created_at": {"$gte": _now() - timedelta(days=LOCAL_DAYS)}}
    if excluded_oids:
        q["_id"] = {"$nin": excluded_oids}
    return await db.videos.find(q, {"creator_id": 1, "created_at": 1}).sort(
        [("likes_count", -1), ("created_at", -1)]).limit(40).to_list(40)


async def _following(db, following: List[ObjectId], excluded_oids) -> List[dict]:
    if not following:
        return []
    q = {**showable_filter(), "creator_id": {"$in": following[:500]},
         "created_at": {"$gte": _now() - timedelta(days=FOLLOWING_DAYS)}, "_id": {"$nin": excluded_oids}}
    return await db.videos.find(q, {"creator_id": 1, "created_at": 1}).sort("created_at", -1).limit(40).to_list(40)


POPULAR_POOL_SECONDS = 300
POPULAR_POOL_SIZE = 400
_popular_cache: dict = {}


def clear_cache():
    _popular_cache.clear()
    _switches.clear()
    _taste_cache.clear()


_switches: Dict[str, tuple] = {}


async def _switch(db, key: str) -> bool:
    """A feature switch, read at most every 30 s per server (For You runs on every page)."""
    import time as _time
    hit = _switches.get(key)
    if hit and _time.monotonic() - hit[0] < 30:
        return hit[1]
    from app.services import features
    try:
        v = (await features.current(db)).get(key) is True
    except Exception:
        v = False
    _switches[key] = (_time.monotonic(), v)
    return v


async def _popular_pool(db) -> List[dict]:
    """Most-liked posts of the last 60 days plus the newest, shared by every
    request for POPULAR_POOL_SECONDS (sorting by likes has no index, so doing it
    per request read two months of posts each time Recombee came up short)."""
    q = {**discover_filter(), "created_at": {"$gte": _now() - timedelta(days=60)}}
    docs = await db.videos.find(q, {"creator_id": 1, "created_at": 1}
                                ).sort("likes_count", -1).limit(POPULAR_POOL_SIZE).to_list(POPULAR_POOL_SIZE)
    seen = {d["_id"] for d in docs}
    newest = await db.videos.find(discover_filter(), {"creator_id": 1, "created_at": 1}
                                  ).sort("created_at", -1).limit(150).to_list(150)
    return docs + [d for d in newest if d["_id"] not in seen]


async def _popular_backup(db, excluded_oids, own) -> List[dict]:
    """Stands in for Recombee when it is unreachable. Never the viewer's own posts."""
    import time as _time
    hit = _popular_cache.get("pool")
    if not hit or _time.monotonic() - hit[0] > POPULAR_POOL_SECONDS:
        hit = (_time.monotonic(), await _popular_pool(db))
        _popular_cache["pool"] = hit
    excluded = set(excluded_oids)
    docs = [d for d in hit[1] if d["_id"] not in excluded and (own is None or d.get("creator_id") != own)]
    random.shuffle(docs)
    docs = docs[:200]
    # The pool can be a few minutes old: re-check these few by id (cheap) so a post
    # made private or deleted since never slips through.
    if docs:
        ok = {d["_id"] async for d in db.videos.find({"_id": {"$in": [d["_id"] for d in docs]}, **discover_filter()},
                                                     {"_id": 1})}
        docs = [d for d in docs if d["_id"] in ok]
    return docs


# ------------------------------------------------------------------ assembly

TASTE_CACHE_SECONDS = 60
TASTE_CACHE_MAX = 20000
_taste_cache: Dict[str, tuple] = {}


async def taste(db, viewer: str) -> Dict[str, int]:
    """{creator_id: +1 liked / -1 tired} from this viewer's recent For You watching.
    Kept a minute per viewer, so paging quickly doesn't re-read their history each time."""
    if viewer == LEGACY_ANON_USER:
        return {}
    import time as _t
    hit = _taste_cache.get(viewer)
    if hit and _t.monotonic() - hit[0] < TASTE_CACHE_SECONDS:
        return hit[1]
    out = await _taste(db, viewer)
    if len(_taste_cache) >= TASTE_CACHE_MAX:
        _taste_cache.clear()
    _taste_cache[viewer] = (_t.monotonic(), out)
    return out


async def _taste(db, viewer: str) -> Dict[str, int]:
    since = _now() - timedelta(hours=TASTE_HOURS)
    rows = await db.feed_impressions.find(
        {"viewer": viewer, "at": {"$gte": since}, "portion": {"$exists": True}},
        {"video_id": 1, "portion": 1}).sort("at", -1).limit(TASTE_SCAN).to_list(TASTE_SCAN)
    if not rows:
        return {}
    creators = {d["_id"]: d.get("creator_id") async for d in db.videos.find(
        {"_id": {"$in": list({r["video_id"] for r in rows})}}, {"creator_id": 1})}
    loves: Dict[str, int] = {}
    skips: Dict[str, int] = {}
    for r in rows:
        c = creators.get(r["video_id"])
        p = r.get("portion")
        if c is None or not isinstance(p, (int, float)):
            continue
        c = str(c)
        if p >= LOVE_AT:
            loves[c] = loves.get(c, 0) + 1
        elif p < SKIP_BELOW:
            skips[c] = skips.get(c, 0) + 1
    out = {c: 1 for c in loves}
    for c, n in skips.items():
        if n >= TIRED_SKIPS and c not in loves:
            out[c] = -1
    return out


def apply_taste(queues: Dict[str, List[dict]], tastes: Dict[str, int]) -> None:
    """Liked creators first, tired ones last, everything else keeps its order."""
    if not tastes:
        return
    for k, q in queues.items():
        if k == "following":
            continue       # people they chose to follow aren't buried by a couple of skips
        q.sort(key=lambda d: -tastes.get(str(d.get("creator_id")), 0))   # stable sort keeps the rest in order


class Page:
    def __init__(self):
        self.items: List[dict] = []      # {"id", "creator_id", "source"}
        self.recomm_id: Optional[str] = None
        self.variant: str = "control"
        self.mix: bool = False              # "feed_mix" switch
        self.timing: Dict[str, float] = {}   # ms per step, for the Server-Timing header
        self.taste: Dict[str, int] = {}      # "fy_taste": creator -> +1 / -1


def _pick(queue: List[dict], used: set, counts: Dict[str, int], prev: Optional[str], strict: bool):
    for i, d in enumerate(queue):
        vid, creator = str(d["_id"]), str(d.get("creator_id"))
        if vid in used:
            continue
        if strict and (creator == prev or counts.get(creator, 0) >= MAX_PER_CREATOR):
            continue
        return queue.pop(i)
    return None


async def build_page(db, *, viewer: str, current_user: Optional[str], scenario: str, limit: int,
                     next_recomm_id: Optional[str], featured: Optional[dict]) -> Page:
    page = Page()
    page.variant = variant_for(viewer)

    user = {}
    if current_user and ObjectId.is_valid(current_user):
        user = await db.users.find_one({"_id": ObjectId(current_user)},
                                       {"following": 1, "tags": 1, "localization": 1, "feed_tune": 1}) or {}
    following = [f for f in (user.get("following") or []) if isinstance(f, ObjectId)]
    own = ObjectId(current_user) if current_user and ObjectId.is_valid(current_user) else None

    slots = limit - (1 if featured else 0)
    # Over-fetch from Recombee: some picks get dropped by the rules below.
    from app.services import recombee_service
    fast = await recombee_service.refresh_switch()
    page.mix = await recombee_service.mix_on()
    want = min(60, max(slots * FAST_OVERFETCH, 20)) if fast else min(100, max(slots * OVERFETCH, 20))

    # What this viewer has already seen. These lookups and Recombee don't
    # depend on each other, so they run at the same time (one after another
    # they were most of the feed's ~1 s on the server).
    async def _watched() -> set:
        if not own:
            return set()
        # The most recent watches only: a heavy viewer can have tens of thousands.
        since = _now() - timedelta(days=WATCHED_LOOKBACK_DAYS)
        cursor = (db.watch_history.find({"user_id": own, "watched_at": {"$gte": since}}, {"video_id": 1})
                  .sort("watched_at", -1).limit(WATCHED_MAX))
        return {str(w["video_id"]) async for w in cursor}

    async def _never() -> set:
        # "Not interested": never shown again, however old, however empty the feed gets.
        if not own:
            return set()
        return {str(w["video_id"]) async for w in
                db.watch_history.find({"user_id": own, "not_interested": True}, {"video_id": 1}).limit(5000)}

    async def _shown() -> set:
        # Everyone on a build that sends no device id shares one viewer id, so
        # those impressions say nothing about the person asking: excluding them
        # would hide more and more of the catalogue from every logged-out
        # viewer as the day's traffic piles up, until the feed came back empty.
        if viewer == LEGACY_ANON_USER:
            return set()
        since = _now() - timedelta(hours=IMPRESSION_LOOKBACK_HOURS)
        cursor = (db.feed_impressions.find({"viewer": viewer, "at": {"$gte": since}}, {"video_id": 1})
                  .sort("at", -1).limit(IMPRESSION_MAX))
        return {str(imp["video_id"]) async for imp in cursor}

    import time as _time

    async def _timed(name, coro):
        t = _time.perf_counter()
        try:
            return await coro
        finally:
            page.timing[name] = (_time.perf_counter() - t) * 1000

    async def _taste() -> Dict[str, int]:
        # Not the 30-second shared switch cache: testers mode decides per viewer.
        from app.services import features as _f
        if not await _f.is_on(db, TASTE_SWITCH):
            return {}
        try:
            return await taste(db, viewer)
        except Exception:
            logger.warning("For You taste failed", exc_info=True)
            return {}

    watched, never, shown, (ids, page.recomm_id), page.taste = await asyncio.gather(
        _timed("watched", _watched()), _never(), _timed("shown", _shown()),
        _timed("recombee", _personal(viewer, scenario, want, next_recomm_id, user.get("tags") or [])),
        _timed("taste", _taste()))
    t_assemble = _time.perf_counter()
    featured_id = str(featured["_id"]) if featured else None
    if featured_id:
        never.add(featured_id)

    # A heavy viewer can have seen nearly everything. Rather than an empty
    # feed, loosen step by step: first allow posts they watched (but weren't
    # shown today), then anything but "Not interested". Unseen posts always
    # come first; the app also drops repeats within one session.
    tiers = [watched | shown | never, shown | never, never]
    picked: list = []
    for excluded in tiers:
        got = await _assemble(db, page, ids, excluded | {it["id"] for it in picked}, own, user, following,
                              slots - len(picked), featured, picked)
        picked += got
        if len(picked) >= max(1, (slots + 1) // 2):
            break
    page.items = picked
    page.timing["assemble"] = (_time.perf_counter() - t_assemble) * 1000
    return page


async def _assemble(db, page, ids, excluded: set, own, user: dict, following: list, slots: int,
                    featured: Optional[dict], already: list) -> list:
    """One pass of the page rules with this exclusion set. Returns new items."""
    if slots <= 0:
        return []
    items: list = []
    excluded_oids = [ObjectId(x) for x in excluded if ObjectId.is_valid(x)]
    city_key = (user.get("localization") or {}).get("city_key")
    city_key = city_key if isinstance(city_key, str) and city_key else None
    quotas = _quotas(slots, page.variant, bool(following), bool(city_key),
                     mix=page.mix, follows=len(following), guest=own is None)
    # Every source at the same time: they don't depend on each other.
    jobs = {"personal": _docs_for(db, ids, excluded) if ids else _popular_backup(db, excluded_oids, own)}
    if page.variant in MIX_VARIANTS:
        country = (user.get("localization") or {}).get("country")
        jobs["fresh"] = _fresh(db, excluded_oids, own, country if isinstance(country, str) else None)
        if page.mix and isinstance(country, str) and country.upper() not in AFRICA:
            # Diaspora: what's trending among Wano's few viewers in London or
            # Houston isn't "home"; Wano-wide trending is closer to it.
            country = None
        jobs["trending"] = _trending(db, excluded_oids, own, country)
        jobs["following"] = _following(db, following, excluded_oids)
        if city_key:
            jobs["local"] = _local(db, city_key, excluded_oids, own)
        if page.variant == "mix_plus":
            jobs["picks"] = _picks(db, excluded, own)
    queues = dict(zip(jobs.keys(), await asyncio.gather(*jobs.values())))

    # Each post counts for its most specific source only.
    claimed = set()
    for k in ("following", "local", "picks", "trending", "fresh", "personal"):   # a rising post is "trending", not "fresh"
        if k in queues:
            queues[k] = [d for d in queues[k] if str(d["_id"]) not in claimed]
            claimed.update(str(d["_id"]) for d in queues[k])

    # "fy_taste": how they watched lately (before feed_tune, so an explicit choice wins).
    apply_taste(queues, page.taste)

    # "feed_tune": what the viewer asked for more and less of.
    if user.get("feed_tune"):
        from app.services import feed_tune
        tune = feed_tune.active(user)
        if tune and await _switch(db, feed_tune.TUNE_SWITCH):
            await feed_tune.apply(db, queues, tune)

    # Drop posts whose creator is banned or deleted.
    creator_ids = {d.get("creator_id") for q in queues.values() for d in q if d.get("creator_id")}
    if creator_ids:
        # One read for both: who exists, and who of them is switched off.
        found = [u async for u in db.users.find({"_id": {"$in": list(creator_ids)}},
                                                {"_id": 1, "is_active": 1, "date_of_birth": 1})]
        known = {u["_id"] for u in found}
        inactive = {u["_id"] for u in found if u.get("is_active") is False}
        if own is None:
            # Signed out: only creators with a known birthday, 16+ (app/services/guest_safe.py).
            from app.services import guest_safe
            inactive |= {u["_id"] for u in found if not guest_safe.public_ok(u)}
        # "teen_reach": under-16 creators are shown only to people who follow
        # them (the "following" part) and to themselves, never to strangers.
        from app.services import teen_reach
        young = ({u["_id"] for u in found if teen_reach.young(u)} - {own} - set(following or [])
                 if own is not None and await teen_reach.on(db) else set())
        for k in queues:
            queues[k] = [d for d in queues[k] if d.get("creator_id") in known and d.get("creator_id") not in inactive
                         and d.get("creator_id") not in young]

    used = set(excluded)
    counts: Dict[str, int] = {}
    prev = None
    if featured:
        prev = str(featured.get("creator_id"))
        counts[prev] = 1
    for it in already:
        c = it.get("creator_id")
        counts[c] = counts.get(c, 0) + 1
        prev = c

    backup_order = ["personal", "trending", "picks", "fresh", "following", "local", "popular"]
    backup_loaded = False

    async def load_backup():
        # Popular recent posts, only when the other sources can't fill the page
        # within the feed rules (e.g. Recombee keeps suggesting one creator).
        nonlocal backup_loaded
        backup_loaded = True
        docs = await _popular_backup(db, [ObjectId(x) for x in used if ObjectId.is_valid(x)], own)
        known_ok = {u["_id"] async for u in db.users.find(
            {"_id": {"$in": list({d.get("creator_id") for d in docs})}, "is_active": {"$ne": False}}, {"_id": 1})}
        if own is None:
            from app.services import guest_safe
            known_ok &= await guest_safe.adult_ids(db, known_ok)
        else:
            from app.services import teen_reach
            known_ok -= await teen_reach.among(db, known_ok) - {own} - set(following or [])
        queues["popular"] = [d for d in docs if d.get("creator_id") in known_ok]

    for src in _slot_plan(slots, quotas):
        choice = None
        for strict in (True, False):
            for attempt in range(2):
                for s in [src] + [b for b in backup_order if b != src]:
                    if s not in queues:
                        continue
                    d = _pick(queues[s], used, counts, prev, strict)
                    if d is not None:
                        choice = (d, s)
                        break
                if choice or backup_loaded:
                    break
                await load_backup()
            if choice:
                break
        if not choice:
            break
        d, s = choice
        vid, creator = str(d["_id"]), str(d.get("creator_id"))
        used.add(vid)
        counts[creator] = counts.get(creator, 0) + 1
        prev = creator
        # Paid points boosts are labelled, so those viewers don't earn the creator points back.
        items.append({"id": vid, "creator_id": creator, "source": "boost" if d.get("stage") == "paid" else s})

    return items


async def record_impressions(db, *, viewer: str, current_user: Optional[str], variant: str,
                             recomm_id: Optional[str], items: List[dict]) -> None:
    if not items or viewer == LEGACY_ANON_USER:
        # Nothing is excluded for the shared legacy viewer, and a watch
        # recorded under it would attach to a stranger's impression and skew
        # the A/B figures, so don't store these at all.
        return
    now = _now()
    docs = [{
        "viewer": viewer, "user_id": ObjectId(current_user) if current_user and ObjectId.is_valid(current_user) else None,
        "video_id": ObjectId(it["id"]), "source": it.get("source"), "variant": variant,
        "recomm_id": recomm_id, "position": i, "at": now,
    } for i, it in enumerate(items)]
    try:
        await db.feed_impressions.insert_many(docs, ordered=False)
    except Exception:
        logger.warning("Could not record %d feed impressions", len(docs))
    from app.services import creators
    # A paid placement isn't the post earning its audience: it doesn't count toward the first-viewers test.
    await creators.record_impressions(db, [it["id"] for it in items if it.get("source") != "sponsored"])


async def record_watch(db, *, viewer: str, video_id: str, portion: float) -> None:
    """Attach the watch result to the most recent impression of that video."""
    if viewer == LEGACY_ANON_USER:
        return   # no impressions are stored for the shared legacy viewer
    since = _now() - timedelta(days=2)
    imp = await db.feed_impressions.find_one(
        {"viewer": viewer, "video_id": ObjectId(video_id), "at": {"$gte": since}},
        sort=[("at", -1)],
    )
    if imp:
        res = await db.feed_impressions.update_one(
            {"_id": imp["_id"], "portion": {"$exists": False}},
            {"$set": {"portion": float(portion), "watched_at": _now()}},
        )
        if getattr(res, "modified_count", 0):
            # First report for this impression: a For You viewer reached the post.
            from app.services import creators
            await creators.record_fy_watch(db, video_id, portion)
        else:
            await db.feed_impressions.update_one(
                {"_id": imp["_id"]},
                {"$max": {"portion": float(portion)}, "$set": {"watched_at": _now()}},
            )


async def report(db, days: int, shapes: bool = False) -> dict:
    """Per variant and per source, computed inside MongoDB (one aggregate)."""
    since = _now() - timedelta(days=days)
    p = {"$ifNull": ["$portion", -1]}          # -1 = shown but never reported watched
    pipeline = [
        {"$match": {"at": {"$gte": since}}},
        {"$group": {
            "_id": {"variant": {"$ifNull": ["$variant", "unknown"]}, "source": {"$ifNull": ["$source", "unknown"]}},
            "impressions": {"$sum": 1},
            "watched": {"$sum": {"$cond": [{"$gte": [p, 0]}, 1, 0]}},
            "portion_sum": {"$sum": {"$cond": [{"$gte": [p, 0]}, p, 0]}},
            "completed": {"$sum": {"$cond": [{"$gte": [p, 0.9]}, 1, 0]}},
            "skipped": {"$sum": {"$cond": [{"$and": [{"$gte": [p, 0]}, {"$lt": [p, 0.2]}]}, 1, 0]}},
        }},
    ]
    keys = ("impressions", "watched", "portion_sum", "completed", "skipped")
    out: Dict[str, dict] = {}
    async for row in db.feed_impressions.aggregate(pipeline):
        v = out.setdefault(row["_id"]["variant"], {**{k: 0 for k in keys}, "by_source": {}})
        v["by_source"][row["_id"]["source"]] = {k: row[k] for k in keys}
        for k in keys:
            v[k] += row[k]

    def finish(row):
        w = row["watched"] or 1
        row["avg_portion"] = round(row.pop("portion_sum") / w, 4)
        row["completion_rate"] = round(row.pop("completed") / w, 4)
        row["skip_rate"] = round(row.pop("skipped") / w, 4)
        row["watch_rate"] = round(row["watched"] / (row["impressions"] or 1), 4)
        return row

    for v in out.values():
        for src in v["by_source"].values():
            finish(src)
        finish(v)
    res = {"days": days, "since": since.isoformat(), "mix_rollout": mix_rollout(),
           "plus_rollout": plus_rollout(), "variants": out}
    if shapes:      # asked for: a second pass over the impressions
        res["by_shape"] = await _by_shape(db, since)
    return res


async def _by_shape(db, since, max_posts: int = 20000) -> dict:
    """The same numbers split by what was shown: wide videos, tall videos,
    photos. To see whether the blurred fill behind wide videos (wide_fill)
    keeps more people watching. Grouped per video in the database first, then
    each video's shape is read in batches (no join, works on any MongoDB)."""
    p = {"$ifNull": ["$portion", -1]}
    pipeline = [
        {"$match": {"at": {"$gte": since}}},
        {"$group": {"_id": "$video_id", "impressions": {"$sum": 1},
                    "watched": {"$sum": {"$cond": [{"$gte": [p, 0]}, 1, 0]}},
                    "portion_sum": {"$sum": {"$cond": [{"$gte": [p, 0]}, p, 0]}},
                    "completed": {"$sum": {"$cond": [{"$gte": [p, 0.9]}, 1, 0]}},
                    "skipped": {"$sum": {"$cond": [{"$and": [{"$gte": [p, 0]}, {"$lt": [p, 0.2]}]}, 1, 0]}}}},
        {"$sort": {"impressions": -1}},
        {"$limit": max_posts},
    ]
    per_video = [r async for r in db.feed_impressions.aggregate(pipeline)]
    shape: Dict = {}
    ids = [r["_id"] for r in per_video if r.get("_id") is not None]
    for i in range(0, len(ids), 1000):
        async for v in db.videos.find({"_id": {"$in": ids[i:i + 1000]}},
                                      {"supports_landscape": 1, "media_type": 1, "images": 1}):
            shape[v["_id"]] = ("photo" if v.get("media_type") == "photo" or v.get("images")
                               else "wide_video" if v.get("supports_landscape") is True else "tall_video")
    keys = ("impressions", "watched", "portion_sum", "completed", "skipped")
    acc: Dict[str, dict] = {}
    for r in per_video:
        k = shape.get(r["_id"])
        if not k:
            continue            # a deleted post
        a = acc.setdefault(k, {"posts": 0, **{x: 0 for x in keys}})
        a["posts"] += 1
        for x in keys:
            a[x] += r[x]
    out = {}
    for k, r in acc.items():
        w = r["watched"] or 1
        out[k] = {"posts": r["posts"], "impressions": r["impressions"], "watched": r["watched"],
                  "avg_portion": round(r["portion_sum"] / w, 4), "completion_rate": round(r["completed"] / w, 4),
                  "skip_rate": round(r["skipped"] / w, 4)}
    return out
