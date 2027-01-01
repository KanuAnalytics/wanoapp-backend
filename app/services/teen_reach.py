"""Under-16 creators stay out of discovery (switch "teen_reach", off by default).

Like TikTok: videos by creators under 16 are not eligible for For You. On Wano
that means For You, New and Trending; their followers still see them (For
You's "following" part, their profile, Following), and so do they themselves.
Only a known birthday counts (unknown is treated as an adult, as everywhere
else in Wano); ages under 8 are impossible dates and ignored, as in
home_ground.is_minor.

- on(db)                 the switch
- young(user)            the rule for one user document
- among(db, ids)         which of these creators are under 16 (empty when off)
- all_young(db)          every under-16 creator, cached briefly (empty when off)
"""
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Optional, Set, Tuple

from bson import ObjectId

SWITCH = "teen_reach"
AGE = 16
IMPLAUSIBLE = 8                      # home_ground.IMPLAUSIBLE_AGE
_TTL = timedelta(seconds=60)
_MAX = 50_000
_cache: Tuple[Optional[int], Optional[datetime], List[ObjectId]] = (None, None, [])


async def on(db) -> bool:
    from app.services import creator_push
    try:
        return await creator_push.on(db, SWITCH)
    except Exception:
        return False


def young(u: Optional[dict], now: Optional[datetime] = None) -> bool:
    from app.services import home_ground
    if not u:
        return False
    years = home_ground.age_of(u.get("date_of_birth"), now)
    return years is not None and IMPLAUSIBLE <= years < AGE


def _filter(now: datetime) -> dict:
    # A few days of slack on the boundary; young() decides exactly.
    return {"date_of_birth": {"$type": "date", "$gt": now - timedelta(days=365 * AGE + 5)}}


async def among(db, ids: Iterable, now: Optional[datetime] = None) -> Set[ObjectId]:
    want = [i for i in set(ids) if isinstance(i, ObjectId)]
    if not want or not await on(db):
        return set()
    now = now or datetime.utcnow()
    return {u["_id"] async for u in db.users.find({"_id": {"$in": want}, **_filter(now)}, {"date_of_birth": 1})
            if young(u, now)}


async def all_young(db, now: Optional[datetime] = None) -> List[ObjectId]:
    global _cache
    if not await on(db):
        return []
    key, at, ids = _cache
    clock = datetime.now(timezone.utc)
    if key == id(db) and at is not None and clock - at <= _TTL:
        return ids
    now = now or datetime.utcnow()
    ids = [u["_id"] async for u in db.users.find(_filter(now), {"date_of_birth": 1}).limit(_MAX) if young(u, now)]
    _cache = (id(db), clock, ids)
    return ids


def forget() -> None:
    global _cache
    _cache = (None, None, [])
